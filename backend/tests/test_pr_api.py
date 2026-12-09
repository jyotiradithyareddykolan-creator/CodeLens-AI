"""Phase 5 PR API: authorization, sync, manual analysis, history, findings, cancel, recovery."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.rate_limit import pr_analysis_rate_limiter, pr_sync_rate_limiter
from app.models import PRAnalysis, PullRequest
from app.pr_analysis import lifecycle
from app.pr_analysis.runner import run_pr_analysis
from app.services.github_service import GitHubServiceError, github_service
from tests.pr_helpers import HEAD_SHA, FakePRGitHub, make_analysis, make_pr, reviewer_factory
from tests.rag_helpers import index_repository, make_repo
from tests.test_pr_workflow import BASE, HEAD


@pytest.fixture(autouse=True)
def env(monkeypatch):
    pr_analysis_rate_limiter.reset()
    pr_sync_rate_limiter.reset()
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
    sent = []
    monkeypatch.setattr(lifecycle, "dispatch_analysis", lambda analysis_id, countdown=0: sent.append(analysis_id) or True)
    yield sent
    pr_analysis_rate_limiter.reset()
    pr_sync_rate_limiter.reset()


@pytest.fixture
def fake_github(monkeypatch):
    fake = FakePRGitHub(BASE, HEAD)
    for name in ("get_pull_request", "list_pull_requests", "compare_commits", "get_blob", "get_file_bytes_at_commit",
                 "list_pull_request_files"):
        monkeypatch.setattr(github_service, name, getattr(fake, name))
    return fake


async def completed_analysis(db_session, session_factory, repo, fake_github):
    pr = await make_pr(db_session, repo)
    analysis = await make_analysis(db_session, pr)
    outcome = await run_pr_analysis(str(analysis.id), session_factory, fake_github, reviewer_factory(None))
    assert outcome.status == "completed"
    return pr, analysis


@pytest.mark.asyncio
async def test_routes_require_authentication(client):
    for method, url in (("get", "/api/repositories/00000000-0000-0000-0000-000000000000/pull-requests"),
                        ("get", "/api/pull-requests/00000000-0000-0000-0000-000000000000"),
                        ("get", "/api/pr-analyses"),
                        ("post", "/api/pull-requests/00000000-0000-0000-0000-000000000000/analyses")):
        resp = await getattr(client, method)(url)
        assert resp.status_code == 401, url


@pytest.mark.asyncio
async def test_other_users_objects_are_404(client, db_session, session_factory, fake_github):
    _, repo, _ = await make_repo(db_session, github_id=1, installation_id=10, repo_id=100)
    _, _, other_headers = await make_repo(db_session, github_id=2, installation_id=20, repo_id=200, name="other")
    pr, analysis = await completed_analysis(db_session, session_factory, repo, fake_github)
    for method, url in (
        ("get", f"/api/repositories/{repo.id}/pull-requests"),
        ("post", f"/api/repositories/{repo.id}/pull-requests/sync"),
        ("get", f"/api/pull-requests/{pr.id}"),
        ("post", f"/api/pull-requests/{pr.id}/analyses"),
        ("get", f"/api/pr-analyses/{analysis.id}"),
        ("get", f"/api/pr-analyses/{analysis.id}/findings"),
        ("get", f"/api/pr-analyses/{analysis.id}/files/hunks?path=app/service.py"),
        ("post", f"/api/pr-analyses/{analysis.id}/cancel"),
    ):
        resp = await getattr(client, method)(url, headers=other_headers)
        assert resp.status_code == 404, url
    history = await client.get("/api/pr-analyses", headers=other_headers)
    assert history.json()["total"] == 0


@pytest.mark.asyncio
async def test_sync_reads_pull_requests_and_is_rate_limited(client, db_session, fake_github, monkeypatch):
    _, repo, headers = await make_repo(db_session)
    resp = await client.post(f"/api/repositories/{repo.id}/pull-requests/sync", headers=headers)
    assert resp.status_code == 200 and resp.json() == {"synced": 1, "created": 1, "updated": 0, "superseded": 0}
    listing = await client.get(f"/api/repositories/{repo.id}/pull-requests", headers=headers)
    item = listing.json()["items"][0]
    assert item["pr_number"] == 7 and item["head_sha"] == HEAD_SHA and item["latest_analysis"] is None
    assert listing.json()["repository_indexed"] is False

    monkeypatch.setattr(pr_sync_rate_limiter, "limit", 1)
    pr_sync_rate_limiter.reset()
    await client.post(f"/api/repositories/{repo.id}/pull-requests/sync", headers=headers)
    limited = await client.post(f"/api/repositories/{repo.id}/pull-requests/sync", headers=headers)
    assert limited.status_code == 429 and "Retry-After" in limited.headers


@pytest.mark.asyncio
async def test_sync_github_failure_is_safe(client, db_session, fake_github):
    _, repo, headers = await make_repo(db_session)
    fake_github.fail["list_pull_requests"] = GitHubServiceError("internal detail token=abc", 500)
    resp = await client.post(f"/api/repositories/{repo.id}/pull-requests/sync", headers=headers)
    assert resp.status_code == 502 and "token" not in resp.text


@pytest.mark.asyncio
async def test_manual_analysis_dedup_force_and_limits(client, db_session, fake_github, env, monkeypatch):
    _, repo, headers = await make_repo(db_session)
    pr = await make_pr(db_session, repo, head_sha="0" * 40)  # stored head is outdated
    first = await client.post(f"/api/pull-requests/{pr.id}/analyses", headers=headers)
    assert first.status_code == 202
    body = first.json()
    assert body["created"] is True and body["dispatched"] is True
    assert body["analysis"]["head_sha"] == HEAD_SHA  # refreshed from GitHub before analysing
    assert body["analysis"]["trigger"] == "manual" and body["analysis"]["is_current"] is True

    again = await client.post(f"/api/pull-requests/{pr.id}/analyses", headers=headers)
    assert again.json()["created"] is False and again.json()["analysis"]["id"] == body["analysis"]["id"]
    assert len(env) == 1

    monkeypatch.setattr(pr_analysis_rate_limiter, "limit", 2)
    limited = await client.post(f"/api/pull-requests/{pr.id}/analyses", headers=headers)
    assert limited.status_code == 429


@pytest.mark.asyncio
async def test_repository_hourly_budget_for_manual_requests(client, db_session, fake_github, monkeypatch):
    monkeypatch.setattr(settings, "PR_ANALYSIS_REPO_HOURLY_LIMIT", 1)
    _, repo, headers = await make_repo(db_session)
    pr = await make_pr(db_session, repo)
    assert (await client.post(f"/api/pull-requests/{pr.id}/analyses", headers=headers)).status_code == 202
    fake_github.head_sha = "9" * 40  # new commit: needs a new analysis
    resp = await client.post(f"/api/pull-requests/{pr.id}/analyses", headers=headers)
    assert resp.status_code == 429 and "hourly" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_report_endpoints(client, db_session, session_factory, fake_github):
    _, repo, headers = await make_repo(db_session)
    await index_repository(db_session, repo, BASE, embed=False)
    pr, analysis = await completed_analysis(db_session, session_factory, repo, fake_github)

    listing = (await client.get(f"/api/repositories/{repo.id}/pull-requests", headers=headers)).json()
    latest = listing["items"][0]["latest_analysis"]
    assert latest["id"] == str(analysis.id) and latest["status"] == "completed" and latest["is_current"]
    assert latest["counts"]["total"] == latest["total_findings"] > 0
    assert latest["counts"]["confirmed"] >= 2

    report = (await client.get(f"/api/pr-analyses/{analysis.id}", headers=headers)).json()
    assert report["merge_base_sha"] == "c" * 40 and report["superseded_by_newer_commits"] is False
    assert any(f["path"] == "app/service.py" and f["hunk_count"] > 0 for f in report["files"])
    assert report["impacts"] and report["stats"]["files"]["analyzed"] >= 1

    findings = (await client.get(f"/api/pr-analyses/{analysis.id}/findings", headers=headers)).json()
    assert findings[0]["severity"] in ("critical", "high")
    security = (await client.get(f"/api/pr-analyses/{analysis.id}/findings?category=security&kind=confirmed_issue",
                                 headers=headers)).json()
    assert security and all(f["category"] == "security" and f["kind"] == "confirmed_issue" for f in security)
    bad = await client.get(f"/api/pr-analyses/{analysis.id}/findings?category=nonsense", headers=headers)
    assert bad.status_code == 422

    hunks = (await client.get(f"/api/pr-analyses/{analysis.id}/files/hunks?path=app/service.py",
                              headers=headers)).json()
    assert hunks["hunks"][0]["id"].startswith("H") and hunks["hunks"][0]["lines"]
    missing = await client.get(f"/api/pr-analyses/{analysis.id}/files/hunks?path=nope.py", headers=headers)
    assert missing.status_code == 404

    history = (await client.get("/api/pr-analyses", headers=headers)).json()
    assert history["total"] == 1 and history["items"][0]["pr_number"] == 7
    detail = (await client.get(f"/api/pull-requests/{pr.id}", headers=headers)).json()
    assert detail["analyses"][0]["id"] == str(analysis.id) and detail["description"] == "Description"

    # A new commit makes the report outdated (still shown, flagged).
    async with session_factory() as s:
        row = await s.get(PullRequest, pr.id)
        row.head_sha = "9" * 40
        await s.commit()
    listing = (await client.get(f"/api/repositories/{repo.id}/pull-requests", headers=headers)).json()
    assert listing["items"][0]["latest_analysis"]["is_current"] is False
    report = (await client.get(f"/api/pr-analyses/{analysis.id}", headers=headers)).json()
    assert report["superseded_by_newer_commits"] is True and report["current_head_sha"] == "9" * 40


@pytest.mark.asyncio
async def test_cancel(client, db_session, session_factory):
    _, repo, headers = await make_repo(db_session)
    pr = await make_pr(db_session, repo)
    analysis = await make_analysis(db_session, pr)
    resp = await client.post(f"/api/pr-analyses/{analysis.id}/cancel", headers=headers)
    assert resp.status_code == 200 and resp.json()["status"] == "cancelled"
    again = await client.post(f"/api/pr-analyses/{analysis.id}/cancel", headers=headers)
    assert again.status_code == 409


@pytest.mark.asyncio
async def test_stuck_analyses_are_recovered_on_read(client, db_session, session_factory, env):
    _, repo, headers = await make_repo(db_session)
    pr = await make_pr(db_session, repo)
    analysis = await make_analysis(db_session, pr, status="running")
    old = lifecycle.utcnow() - timedelta(minutes=settings.PR_ANALYSIS_STALE_MINUTES + 5)
    async with session_factory() as s:
        row = await s.get(PRAnalysis, analysis.id)
        row.heartbeat_at = old
        row.lease_token = "dead-worker"
        row.attempts = 1
        await s.commit()
    detail = (await client.get(f"/api/pull-requests/{pr.id}", headers=headers)).json()
    async with session_factory() as s:
        row = await s.get(PRAnalysis, analysis.id)
    assert row.status == "pending" and row.lease_token is None
    assert env == [analysis.id]  # re-sent
    assert detail["active_analysis"]["id"] == str(analysis.id)

    # A pending analysis whose message was lost long ago is re-sent too.
    async with session_factory() as s:
        row = await s.get(PRAnalysis, analysis.id)
        row.dispatched_at = lifecycle.utcnow() - timedelta(minutes=5)
        await s.commit()
    await client.get(f"/api/repositories/{repo.id}/pull-requests", headers=headers)
    assert env == [analysis.id, analysis.id]


@pytest.mark.asyncio
async def test_stale_running_analysis_fails_after_max_attempts(client, db_session, session_factory, env):
    _, repo, headers = await make_repo(db_session)
    pr = await make_pr(db_session, repo)
    analysis = await make_analysis(db_session, pr, status="running")
    async with session_factory() as s:
        row = await s.get(PRAnalysis, analysis.id)
        row.heartbeat_at = lifecycle.utcnow() - timedelta(hours=2)
        row.attempts = settings.PR_ANALYSIS_MAX_ATTEMPTS
        await s.commit()
    report = (await client.get(f"/api/pr-analyses/{analysis.id}", headers=headers)).json()
    assert report["status"] == "failed" and "stopped responding" in report["error_message"]
    assert env == []


@pytest.mark.asyncio
async def test_force_rerun_resets_completed_analysis(client, db_session, session_factory, fake_github, env):
    _, repo, headers = await make_repo(db_session)
    pr, analysis = await completed_analysis(db_session, session_factory, repo, fake_github)
    same = (await client.post(f"/api/pull-requests/{pr.id}/analyses", headers=headers)).json()
    assert same["created"] is False and same["analysis"]["status"] == "completed"
    forced = (await client.post(f"/api/pull-requests/{pr.id}/analyses", json={"force": True}, headers=headers)).json()
    assert forced["created"] is True and forced["analysis"]["id"] == str(analysis.id)
    assert forced["analysis"]["status"] == "pending" and forced["analysis"]["total_findings"] == 0
    async with session_factory() as s:
        assert (await s.get(PullRequest, pr.id)).latest_analysis_id is None
        rows = (await s.execute(select(PRAnalysis))).scalars().all()
    assert len(rows) == 1
