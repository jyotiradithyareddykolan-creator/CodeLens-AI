"""Phase 7: indexing API extensions, push branch selection and PR-analysis freshness."""

import pytest
from sqlalchemy import update

from app.core.config import settings
from app.models import IndexingJob, Repository
from app.pr_analysis.graph_impact import load_graph_evidence
from app.pr_analysis.runner import run_pr_analysis
from app.schemas.indexing import StartIndexingRequest
from app.services.webhook_service import push_target
from tests.graph_helpers import C1, PY_FILES, apply
from tests.pr_helpers import FakePRGitHub, make_analysis, make_pr
from tests.rag_helpers import make_repo
from tests.test_indexing_api import dispatched, setup  # noqa: F401 (fixture)
from tests.test_pr_workflow import BASE, HEAD
from tests.test_store import make_repo as make_store_repo

SHA = "e" * 40


# ------------------------------------------------------------------ indexing API

@pytest.mark.asyncio
async def test_start_indexing_accepts_a_branch_and_rejects_unsafe_refs(client, db_session, dispatched):
    repo, headers = await setup(db_session)
    bad = await client.post(f"/api/v1/repositories/{repo.id}/index", headers=headers,
                            json={"ref": "../../etc/passwd"})
    assert bad.status_code == 422
    for value in ("-x", "a..b", "x.lock", "a//b", "a b"):
        with pytest.raises(ValueError):
            StartIndexingRequest(ref=value)
    ok = await client.post(f"/api/v1/repositories/{repo.id}/index", headers=headers, json={"ref": "feature/x-1"})
    assert ok.status_code == 202 and ok.json()["requested_ref"] == "feature/x-1"
    assert ok.json()["mode"] is None and len(dispatched) == 1


@pytest.mark.asyncio
async def test_status_reports_branch_target_graph_and_last_success(client, db_session, dispatched):
    repo, headers = await setup(db_session)
    other_repo, other_headers = await setup(db_session, github_id=2, installation_id=20, repo_id=200)
    db_session.add(IndexingJob(repository_id=repo.id, status="succeeded", mode="incremental", commit_sha=SHA,
                               duration_ms=1234, stats={"files_parsed": 1, "embeddings_reused": 9}))
    db_session.add(IndexingJob(repository_id=repo.id, status="failed", error_message="boom", commit_sha="f" * 40))
    await db_session.execute(update(Repository).where(Repository.id == repo.id).values(
        is_indexed=True, indexing_status="indexed", last_indexed_commit=SHA, indexed_ref="main",
        target_commit_sha="f" * 40, target_ref="main", graph_commit_sha=SHA, graph_status="ready",
        graph_version=1))
    await db_session.commit()
    body = (await client.get(f"/api/v1/repositories/{repo.id}/index/status", headers=headers)).json()
    assert (body["indexed_ref"], body["target_commit_sha"], body["graph_commit_sha"]) == ("main", "f" * 40, SHA)
    assert body["graph_status"] == "ready"
    assert body["last_successful_job"]["mode"] == "incremental"
    assert body["last_successful_job"]["duration_ms"] == 1234
    assert body["last_successful_job"]["stats"]["embeddings_reused"] == 9
    assert body["latest_job"]["status"] in ("failed", "succeeded")
    # Ownership: another user's repository is not visible.
    assert (await client.get(f"/api/v1/repositories/{repo.id}/index/status", headers=other_headers)).status_code \
        == 404
    assert (await client.get(f"/api/v1/repositories/{other_repo.id}/index/status", headers=headers)).status_code \
        == 404


# ------------------------------------------------------------------ push webhook

def test_push_follows_the_indexed_branch_and_ignores_deletions_and_tags():
    repo = Repository(default_branch="main", indexed_ref=None)
    assert push_target(repo, {"ref": "refs/heads/main", "after": SHA}) == (SHA, "main")
    assert push_target(repo, {"ref": "refs/heads/dev", "after": SHA}) is None
    assert push_target(repo, {"ref": "refs/tags/v1", "after": SHA}) is None
    assert push_target(repo, {"ref": "refs/heads/main", "after": "0" * 40, "deleted": True}) is None
    assert push_target(repo, {"ref": "refs/heads/main", "after": "not-a-sha"}) is None
    assert push_target(repo, {"ref": "refs/heads/main", "after": SHA, "forced": True}) == (SHA, "main")
    switched = Repository(default_branch="main", indexed_ref="release")
    assert push_target(switched, {"ref": "refs/heads/release", "after": SHA}) == (SHA, "release")
    assert push_target(switched, {"ref": "refs/heads/main", "after": SHA}) is None


# ------------------------------------------------------------------ PR analysis freshness

@pytest.fixture
def no_ai(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)


@pytest.mark.asyncio
async def test_graph_evidence_reports_pending_indexing_and_a_graph_behind_the_index(db_session):
    repo_id = await make_store_repo(db_session)
    await apply(db_session, repo_id, PY_FILES, C1)
    repo = await db_session.get(Repository, repo_id)
    repo.is_indexed, repo.last_indexed_commit = True, C1
    await db_session.commit()
    current = await load_graph_evidence(db_session, repo_id, {}, [])
    assert current.confidence == "current" and not current.indexing_pending and current.index_commit == C1

    db_session.add(IndexingJob(repository_id=repo_id, status="running"))
    await db_session.commit()
    pending = await load_graph_evidence(db_session, repo_id, {}, [])
    assert pending.indexing_pending and pending.stats()["indexing_pending"] is True

    repo.last_indexed_commit = "9" * 40  # snapshot moved on, graph did not
    repo.graph_status = "ready"
    await db_session.commit()
    behind = await load_graph_evidence(db_session, repo_id, {}, [])
    # status_of reports "stale": evidence is used but never labelled current.
    assert behind.used and behind.graph_behind_index and behind.confidence == "stale"


@pytest.mark.asyncio
async def test_historical_pr_impact_survives_reindexing_that_deletes_the_file(client, db_session, session_factory,
                                                                             no_ai):
    from tests.test_pr_graph import COMMIT, index_like_github

    user, repo, headers = await make_repo(db_session)
    await index_like_github(db_session, repo, BASE)
    pr = await make_pr(db_session, repo)
    analysis = await make_analysis(db_session, pr)
    assert (await run_pr_analysis(str(analysis.id), session_factory, FakePRGitHub(BASE, HEAD))).status == "completed"
    before = (await client.get(f"/api/v1/pr-analyses/{analysis.id}", headers=headers)).json()["impacts"]
    assert any(i["relationship_kind"] == "CALLS" for i in before)

    # The calling file disappears from the repository; the frozen report does not change.
    from sqlalchemy import select

    from app.indexing.store import apply_snapshot
    from app.models import IndexedFile

    await apply_snapshot(db_session, repo.id, "d" * 40, [], ["app/api.py"])
    await db_session.commit()
    assert (await db_session.execute(select(IndexedFile).where(IndexedFile.file_path == "app/api.py"))).first() \
        is None
    after = (await client.get(f"/api/v1/pr-analyses/{analysis.id}", headers=headers)).json()["impacts"]
    assert after == before and all(i["graph_commit_sha"] in (COMMIT, None) for i in after)
