"""Phase 8: API-wide contracts, checked against every route in the OpenAPI schema.

* Every non-public route rejects anonymous callers and invalid tokens with 401.
* No route gives one user another user's repository, job, file, conversation, pull
  request or analysis (404, so existence is not disclosed), and nothing is modified.
* Unhandled errors become a JSON 500 without internals, readable through CORS.
* Timestamps are serialised with a UTC offset on every backend.
"""

import uuid

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.security import create_access_token
from app.database.session import get_async_db
from app.indexing import jobs as job_service
from app.main import app
from app.models import Conversation, IndexedFile, IndexingJob, Repository
from tests.pr_helpers import make_analysis, make_pr
from tests.rag_helpers import index_repository, make_repo

# Routes that are deliberately reachable without a session.
PUBLIC = {
    ("GET", "/api/v1/system/health"), ("GET", "/api/v1/system/ready"),
    ("GET", "/api/v1/auth/github"), ("GET", "/api/v1/auth/github/login"), ("GET", "/api/v1/auth/callback"),
    ("GET", "/api/v1/auth/me"),  # reports {"authenticated": false}
    ("POST", "/api/v1/auth/logout"),  # stateless JWT: nothing to revoke
    ("POST", "/api/v1/webhooks/github"),  # authenticated by the HMAC signature instead
}

# Plausible values for required query parameters and bodies, so requests get past validation
# and reach the ownership check.
QUERY = {"q": "helper", "path": "app/auth.py", "qualified_name": "verify_token"}
BODIES = {
    ("POST", "/api/v1/repositories/{repo_id}/graph/impact"): {"targets": [{"file_path": "app/auth.py"}]},
    ("POST", "/api/v1/conversations/{conversation_id}/messages"): {"content": "How are tokens verified?"},
    ("PATCH", "/api/v1/conversations/{conversation_id}"): {"title": "renamed"},
    ("POST", "/api/v1/pull-requests/{pr_id}/analyses"): {"force": False},
    ("POST", "/api/v1/repositories/connect"): {"installation_id": str(uuid.uuid4()), "github_repo_id": 1},
}


def operations():
    for path, ops in app.openapi()["paths"].items():
        if not path.startswith("/api/v1"):
            continue
        for method, op in ops.items():
            required = [p["name"] for p in op.get("parameters", []) if p.get("in") == "query" and p.get("required")]
            yield method.upper(), path, required


def fill(path: str, ids: dict) -> str:
    for name, value in ids.items():
        path = path.replace("{" + name + "}", str(value))
    return path


def test_every_v1_route_is_also_served_under_the_unversioned_prefix():
    paths = app.openapi()["paths"]
    v1 = {p[len("/api/v1"):] for p in paths if p.startswith("/api/v1/")}
    legacy = {p[len("/api"):] for p in paths if p.startswith("/api/") and not p.startswith("/api/v1/")}
    assert v1 == legacy and len(v1) > 40


@pytest.mark.asyncio
@pytest.mark.parametrize("token", [None, "not-a-jwt", create_access_token(str(uuid.uuid4()))])
async def test_every_private_route_requires_a_valid_session(client, token):
    ids = {name: uuid.uuid4() for name in ("repo_id", "job_id", "file_id", "conversation_id", "pr_id",
                                             "analysis_id", "installation_id")}
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    checked = 0
    for method, path, required in operations():
        if (method, path) in PUBLIC:
            continue
        response = await client.request(method, fill(path, ids), headers=headers,
                                        params={k: QUERY.get(k, "1") for k in required},
                                        json=BODIES.get((method, path)))
        assert response.status_code == 401, (method, path, response.status_code, response.text[:200])
        assert response.json()["detail"] == "Authentication required"
        checked += 1
    assert checked >= 45


@pytest.mark.asyncio
async def test_no_route_exposes_or_changes_another_users_resources(client, db_session, monkeypatch):
    monkeypatch.setattr(job_service, "dispatch_index_job", lambda job_id: "task")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
    owner, repo, owner_headers = await make_repo(db_session, name="victim")
    owner_id, repo_id = owner.id, repo.id
    await index_repository(db_session, repo)
    _, _, intruder_headers = await make_repo(db_session, github_id=2, installation_id=20, repo_id=200, name="mine")
    job = IndexingJob(id=uuid.uuid4(), repository_id=repo_id, status="failed", error_message="boom")
    conversation = Conversation(id=uuid.uuid4(), user_id=owner_id, repository_id=repo_id, title="private")
    ids = {"repo_id": repo_id, "job_id": job.id, "conversation_id": conversation.id}
    db_session.add_all([job, conversation])
    await db_session.commit()
    pr = await make_pr(db_session, await db_session.get(Repository, repo_id))
    ids["pr_id"] = pr.id
    analysis = await make_analysis(db_session, pr, status="completed")
    ids["analysis_id"] = analysis.id
    ids["file_id"] = (await db_session.execute(
        select(IndexedFile.id).where(IndexedFile.repository_id == repo_id))).scalar()

    checked = 0
    for method, path, required in operations():
        if (method, path) in PUBLIC or not any("{" + name + "}" in path for name in ids):
            continue
        response = await client.request(method, fill(path, ids), headers=intruder_headers,
                                        params={k: QUERY.get(k, "1") for k in required},
                                        json=BODIES.get((method, path)))
        assert response.status_code == 404, (method, path, response.status_code, response.text[:200])
        checked += 1
    assert checked >= 40

    # Nothing changed: the repository, its job, the conversation and the analysis are intact.
    db_session.expire_all()
    assert (await db_session.get(Repository, repo_id)) is not None
    assert (await db_session.get(IndexingJob, ids["job_id"])).status == "failed"
    assert (await db_session.get(Conversation, ids["conversation_id"])).title == "private"
    listing = (await client.get("/api/v1/pr-analyses", headers=intruder_headers)).json()
    assert listing["items"] == []
    mine = (await client.get(f"/api/v1/repositories/{repo_id}", headers=owner_headers))
    assert mine.status_code == 200


@pytest.mark.asyncio
async def test_unhandled_errors_are_json_without_internals_and_keep_cors(client, db_session):
    _, repo, headers = await make_repo(db_session)
    previous = app.dependency_overrides[get_async_db]

    async def broken():
        raise RuntimeError("could not connect to postgresql://admin:hunter2@10.0.0.5/codelens")
        yield  # pragma: no cover

    app.dependency_overrides[get_async_db] = broken
    origin = settings.BACKEND_CORS_ORIGINS[0]
    try:
        response = await client.get(f"/api/v1/repositories/{repo.id}", headers={**headers, "Origin": origin})
    finally:
        app.dependency_overrides[get_async_db] = previous
    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers.get("access-control-allow-origin") == origin
    body = response.text
    assert "hunter2" not in body and "postgresql" not in body and "Traceback" not in body
    assert response.json()["detail"].startswith("Something went wrong on the server")


@pytest.mark.asyncio
async def test_validation_and_missing_resources_use_the_same_error_shape(client, db_session):
    _, repo, headers = await make_repo(db_session)
    bad_id = await client.get("/api/v1/repositories/not-a-uuid", headers=headers)
    missing = await client.get(f"/api/v1/repositories/{uuid.uuid4()}", headers=headers)
    unknown = await client.get("/api/v1/no-such-route", headers=headers)
    assert (bad_id.status_code, missing.status_code, unknown.status_code) == (422, 404, 404)
    for response in (bad_id, missing, unknown):
        assert response.headers["content-type"].startswith("application/json") and "detail" in response.json()


@pytest.mark.asyncio
async def test_timestamps_carry_a_utc_offset(client, db_session):
    _, repo, headers = await make_repo(db_session)
    repo_id = repo.id
    db_session.expire_all()  # read back from the database, as a later request would
    body = (await client.get(f"/api/v1/repositories/{repo_id}", headers=headers)).json()
    assert body["created_at"].endswith(("Z", "+00:00")), body["created_at"]
    loaded = await db_session.get(Repository, repo_id)
    assert loaded.created_at.tzinfo is not None
