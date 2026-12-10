"""Phase 8: one repository through every feature, end to end.

Index (Phase 3/7 pipeline) -> RAG search and chat with citations (Phase 4) -> dependency
graph callers (Phase 6) -> PR analysis with graph impact and affected tests (Phase 5/6)
-> incremental re-index that deletes a caller (Phase 7) -> graph, search and source
reflect the new snapshot while the historical PR report is unchanged. A second user
must not reach any of it.

GitHub and Gemini are in-process fakes; parsing, chunking, persistence, retrieval,
graph resolution, PR analysis and the HTTP API are real.
"""

import json
import re

import httpx
import pytest

from app.api.v1.chat import get_chat_service
from app.core.config import settings
from app.core.rate_limit import chat_rate_limiter
from app.api.v1 import indexing as indexing_api
from app.indexing import jobs as job_service
from app.indexing.embeddings import GeminiEmbedder
from app.indexing.jobs import request_indexing
from app.indexing.pipeline import IndexingPipeline
from app.main import app
from app.models import Repository
from app.pr_analysis.runner import run_pr_analysis
from app.rag.chat import ChatService
from app.rag.generation import GeminiAnswerGenerator
from tests.pr_helpers import FakePRGitHub, ScriptedReviewer, make_analysis, make_pr, reviewer_factory
from tests.rag_helpers import FakeEmbedder, GeminiStub, gemini_response, hash_embedding, make_repo
from app.database.session import get_async_db
from tests.test_pipeline import (  # noqa: F401  (fixtures: SQLite and, when configured, PostgreSQL)
    FakeGitHub,
    backend,
    db_session,
    pg_factory,
    postgres_schema,
    session_factory,
)
from tests.test_pr_workflow import BASE, HEAD

C1 = "c" * 40  # the PR helpers' merge base: the indexed commit matches the PR base
C2 = "d" * 40
API_KEY = "test-gemini-key-0123456789"
MODEL = settings.GEMINI_EMBEDDING_MODEL
DIMS = settings.GEMINI_EMBEDDING_DIMENSIONS


class HashGemini:
    """batchEmbedContents with identifier-aware hash vectors, so vector search ranks."""

    def __init__(self):
        self.texts = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.texts += len(body["requests"])
        return httpx.Response(200, json={
            "embeddings": [{"values": hash_embedding(r["content"]["parts"][0]["text"])} for r in body["requests"]],
            "usageMetadata": {"promptTokenCount": 10 * len(body["requests"])},
        })


def embedder(fake: HashGemini):
    async def no_sleep(_):
        return None

    return lambda: GeminiEmbedder(api_key=API_KEY, model=MODEL, dimensions=DIMS, batch_size=8,
                                  transport=httpx.MockTransport(fake), sleep=no_sleep)


def cite_source_defining(symbol: str):
    """Fake Gemini answer citing whichever retrieved source defines ``symbol``."""

    def respond(body: dict) -> httpx.Response:
        prompt = body["contents"][-1]["parts"][0]["text"]
        blocks = re.findall(r'<source id="(S\d+)"[^>]*>(.*?)</source>', prompt, re.S)
        source = next(sid for sid, text in blocks if f"def {symbol}" in text)
        return httpx.Response(200, json=gemini_response({
            "answer": f"`{symbol}` joins the first and last name [{source}].",
            "citations": [{"source_id": source, "note": "definition"}],
            "relationships": "", "evidence": "sufficient",
        }))

    return respond


@pytest.fixture
def api_db(session_factory):
    """Serve the HTTP API from the same backend the test writes to."""
    previous = app.dependency_overrides.get(get_async_db)

    async def override():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_async_db] = override
    yield
    app.dependency_overrides[get_async_db] = previous


@pytest.fixture
def platform(monkeypatch, api_db):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", API_KEY)
    chat_rate_limiter.reset()
    dispatched = []
    monkeypatch.setattr(job_service, "dispatch_index_job", lambda job_id: dispatched.append(job_id) or "task")
    query_embedder = FakeEmbedder()
    monkeypatch.setattr(indexing_api, "GeminiEmbedder", lambda: query_embedder)  # search: never the real API
    yield dispatched, query_embedder
    app.dependency_overrides.pop(get_chat_service, None)
    chat_rate_limiter.reset()


@pytest.mark.asyncio
async def test_repository_flows_through_every_feature_and_history_stays_frozen(
        client, db_session, session_factory, platform):
    api = "/api/v1/repositories"
    user, repo, headers = await make_repo(db_session, name="shop")
    _, other_repo, other_headers = await make_repo(db_session, github_id=2, installation_id=20, repo_id=200,
                                                   name="other")
    dispatched, query_embedder = platform
    v2 = {k: v for k, v in BASE.items() if k != "app/api.py"}  # the caller of format_name is deleted
    github = FakeGitHub({C1: BASE, C2: v2})
    github.head = C1
    gemini = HashGemini()
    pipeline = IndexingPipeline(session_factory, github, embedder(gemini), dispatch=lambda job_id: "task")

    # 1. Index through the API (job queued -> worker pipeline).
    started = await client.post(f"{api}/{repo.id}/index", headers=headers)
    assert started.status_code == 202 and [str(j) for j in dispatched] == [started.json()["id"]]
    assert (await pipeline.run(started.json()["id"])).status == "succeeded"
    status = (await client.get(f"{api}/{repo.id}/index/status", headers=headers)).json()
    assert (status["last_indexed_commit"], status["graph_commit_sha"], status["graph_status"]) == (C1, C1, "ready")
    assert status["latest_job"]["mode"] == "initial" and status["total_files"] == 4

    # 2. RAG: search finds the function; chat cites it at the right file, lines and commit.
    hits = (await client.get(f"{api}/{repo.id}/search", headers=headers,
                             params={"q": "format_name", "mode": "hybrid"})).json()["results"]
    assert hits[0]["file_path"] == "app/service.py" and hits[0]["chunk"]["commit_sha"] == C1
    assert query_embedder.queries == ["format_name"] and gemini.texts > 0  # vector search really ran
    stub = GeminiStub(cite_source_defining("format_name"))
    app.dependency_overrides[get_chat_service] = lambda: ChatService(
        embedder_factory=lambda: FakeEmbedder(),
        generator_factory=lambda: GeminiAnswerGenerator(api_key=API_KEY, transport=stub.transport()),
    )
    conversation = (await client.post(f"{api}/{repo.id}/conversations", headers=headers)).json()
    turn = await client.post(f"/api/v1/conversations/{conversation['id']}/messages", headers=headers,
                             json={"content": "How does format_name build a name?"})
    assert turn.status_code == 201, turn.text
    citation = turn.json()["assistant_message"]["citations"][0]
    assert (citation["file_path"], citation["commit_sha"]) == ("app/service.py", C1)
    source = (await client.get(f"{api}/{repo.id}/index/source", headers=headers,
                               params={"path": citation["file_path"]})).json()
    cited = source["content"].splitlines()[citation["start_line"] - 1:citation["end_line"]]
    assert source["commit_sha"] == C1 and any("def format_name" in line for line in cited)

    # 3. Dependency graph: the same function, its node and its callers.
    found = (await client.get(f"{api}/{repo.id}/graph/search", headers=headers,
                              params={"q": "format_name", "kind": "function"})).json()
    node = next(n for n in found["items"] if n["qualified_name"] == "format_name")
    assert node["file_path"] == "app/service.py" and found["graph_commit_sha"] == C1
    assert node["start_line"] <= citation["start_line"] <= node["end_line"]  # chat and graph agree
    callers = (await client.get(f"{api}/{repo.id}/graph/callers", headers=headers,
                                params={"path": "app/service.py", "qualified_name": "format_name"})).json()
    assert [(c["node"]["qualified_name"], c["file_path"], c["resolution"]) for c in callers["items"]] \
        == [("handler", "app/api.py", "resolved")]

    # 4. A pull request changes the function; the report names its callers and affected tests.
    pr = await make_pr(db_session, repo)
    analysis = await make_analysis(db_session, pr)
    outcome = await run_pr_analysis(str(analysis.id), session_factory, FakePRGitHub(BASE, HEAD),
                                    review_client_factory=reviewer_factory(ScriptedReviewer()))
    assert outcome.status == "completed", outcome
    report = (await client.get(f"/api/v1/pr-analyses/{analysis.id}", headers=headers)).json()
    calls = {(i["source_symbol"], i["affected_symbol"], i["affected_file_path"])
             for i in report["impacts"] if i["relationship_kind"] == "CALLS"}
    assert ("format_name", "handler", "app/api.py") in calls
    assert ("load_users", "test_load_users", "tests/test_service.py") in calls
    assert all(i["graph_commit_sha"] == C1 and i["resolution"] == "resolved"
               for i in report["impacts"] if i["relationship_kind"] == "CALLS")
    assert report["stats"]["graph"]["confidence"] == "current"
    assert not report["stats"]["graph"]["indexing_pending"]
    findings = (await client.get(f"/api/v1/pr-analyses/{analysis.id}/findings", headers=headers)).json()
    signature = next(f for f in findings if (f["rule_id"] or "").startswith("api.") and f["symbol"] == "format_name")
    assert signature["kind"] == "confirmed_issue" and "`handler` (app/api.py:5)" in signature["description"]

    # 5. The caller is deleted upstream; a push re-indexes incrementally.
    github.head = C2
    async with session_factory() as s:
        job, created = await request_indexing(s, await s.get(Repository, repo.id), trigger="push", commit_sha=C2)
    assert created and (await pipeline.run(job.id)).status == "succeeded"
    status = (await client.get(f"{api}/{repo.id}/index/status", headers=headers)).json()
    assert status["latest_job"]["mode"] == "incremental"
    assert status["latest_job"]["stats"]["files_deleted"] == 1 and status["latest_job"]["stats"]["files_parsed"] == 0
    assert (status["last_indexed_commit"], status["graph_commit_sha"], status["target_commit_sha"]) == (C2, C2, None)

    # 6. Graph, search and source now describe C2 only.
    callers = (await client.get(f"{api}/{repo.id}/graph/callers", headers=headers,
                                params={"path": "app/service.py", "qualified_name": "format_name"})).json()
    assert callers["items"] == [] and callers["graph_commit_sha"] == C2
    hits = (await client.get(f"{api}/{repo.id}/search", headers=headers,
                             params={"q": "handler request", "mode": "hybrid"})).json()["results"]
    assert all(h["file_path"] != "app/api.py" for h in hits)
    assert all(h["chunk"]["commit_sha"] == C2 for h in hits)
    gone = await client.get(f"{api}/{repo.id}/index/source", headers=headers, params={"path": "app/api.py"})
    assert gone.status_code == 404 and "not in the current index" in gone.json()["detail"]
    graph_status = (await client.get(f"{api}/{repo.id}/graph/status", headers=headers)).json()
    assert graph_status["is_current"] and graph_status["graph_commit_sha"] == C2

    # 7. History is frozen: the report and the earlier chat answer are unchanged.
    later = (await client.get(f"/api/v1/pr-analyses/{analysis.id}", headers=headers)).json()
    assert later == report
    messages = (await client.get(f"/api/v1/conversations/{conversation['id']}/messages", headers=headers)).json()
    assert messages[-1]["citations"][0] == citation

    # 8. Another user reaches none of it (404, never 403, so existence is not disclosed).
    for method, url, params in [
        ("GET", f"{api}/{repo.id}/index/status", None),
        ("GET", f"{api}/{repo.id}/search", {"q": "format_name"}),
        ("GET", f"{api}/{repo.id}/index/source", {"path": "app/service.py"}),
        ("GET", f"{api}/{repo.id}/graph/callers", {"path": "app/service.py", "qualified_name": "format_name"}),
        ("POST", f"{api}/{repo.id}/index", None),
        ("GET", f"/api/v1/pr-analyses/{analysis.id}", None),
        ("GET", f"/api/v1/pull-requests/{pr.id}", None),
        ("GET", f"/api/v1/conversations/{conversation['id']}", None),
    ]:
        response = await client.request(method, url, headers=other_headers, params=params)
        assert response.status_code == 404, (method, url, response.status_code)
    history = (await client.get("/api/v1/pr-analyses", headers=other_headers)).json()
    assert history["items"] == [] and other_repo


@pytest.mark.asyncio
async def test_graph_search_rejects_an_unknown_kind_instead_of_returning_nothing(client, db_session, api_db):
    _, repo, headers = await make_repo(db_session)
    bad = await client.get(f"/api/v1/repositories/{repo.id}/graph/search", headers=headers,
                           params={"q": "x", "kind": "symbol"})
    assert bad.status_code == 422 and "function" in bad.json()["detail"]
    ok = await client.get(f"/api/v1/repositories/{repo.id}/graph/search", headers=headers,
                          params={"q": "x", "kind": "function"})
    assert ok.status_code == 200


class DisconnectingGitHub(FakePRGitHub):
    """Disconnects the repository (as its owner would, through the API) mid-analysis."""

    def __init__(self, *args, disconnect, **kwargs):
        super().__init__(*args, **kwargs)
        self.disconnect = disconnect

    async def compare_commits(self, inst, owner, repo, base, head):
        await self.disconnect()
        return await super().compare_commits(inst, owner, repo, base, head)


@pytest.mark.asyncio
async def test_disconnecting_a_repository_during_pr_analysis_leaves_nothing_behind(
        client, db_session, session_factory, platform):
    from sqlalchemy import func, select

    from app.models import Finding, ImpactRelationship, PRAnalysis, PullRequest

    _, repo, headers = await make_repo(db_session, name="leaving")
    repo_id = repo.id
    pr = await make_pr(db_session, repo)
    analysis = await make_analysis(db_session, pr)
    analysis_id = analysis.id

    async def disconnect():
        response = await client.delete(f"/api/v1/repositories/{repo_id}", headers=headers)
        assert response.status_code == 200, response.text

    github = DisconnectingGitHub(BASE, HEAD, disconnect=disconnect)
    outcome = await run_pr_analysis(str(analysis_id), session_factory, github,
                                    review_client_factory=reviewer_factory(ScriptedReviewer()))
    assert outcome.status in ("lost", "failed", "superseded"), outcome  # never "completed", never an exception

    async with session_factory() as s:
        for model in (Repository, PullRequest, PRAnalysis, Finding, ImpactRelationship):
            assert (await s.execute(select(func.count()).select_from(model))).scalar_one() == 0, model
    assert (await client.get(f"/api/v1/pr-analyses/{analysis_id}", headers=headers)).status_code == 404
