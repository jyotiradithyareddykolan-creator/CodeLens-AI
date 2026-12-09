"""Phase 5 webhook hardening: idempotency, ordering, installation ownership, post-commit dispatch."""

import json

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.models import PRAnalysis, PullRequest
from app.services.webhook_service import WebhookService
from tests.pr_helpers import BASE_SHA, HEAD_SHA
from tests.rag_helpers import make_repo

NEW_HEAD = "d" * 40


def pr_event(action: str, *, head: str = HEAD_SHA, base: str = BASE_SHA, updated: str = "2026-12-01T10:00:00Z",
             installation: int = 10, repo_id: int = 100, number: int = 7, state: str = "open",
             merged: bool = False, draft: bool = False, changes=None) -> dict:
    payload = {
        "action": action,
        "number": number,
        "pull_request": {
            "number": number, "title": "Add feature", "body": "body", "state": state, "merged": merged,
            "draft": draft, "updated_at": updated, "html_url": f"https://github.com/o/r/pull/{number}",
            "user": {"login": "dev"}, "base": {"ref": "main", "sha": base},
            "head": {"ref": "feature", "sha": head, "repo": {"full_name": "o/r"}},
        },
        "repository": {"id": repo_id, "full_name": "org1/svc"},
        "installation": {"id": installation},
    }
    if changes is not None:
        payload["changes"] = changes
    return payload


async def post(client, payload: dict, delivery: str):
    return await client.post("/api/webhooks/github", content=json.dumps(payload).encode(), headers={
        "X-GitHub-Delivery": delivery, "X-GitHub-Event": "pull_request", "Content-Type": "application/json"})


async def analyses(session_factory):
    async with session_factory() as s:
        return (await s.execute(select(PRAnalysis).order_by(PRAnalysis.created_at))).scalars().all()


async def the_pr(session_factory):
    async with session_factory() as s:
        return (await s.execute(select(PullRequest))).scalar_one()


@pytest.fixture
def dispatched(monkeypatch):
    calls = []
    monkeypatch.setattr(WebhookService, "_dispatch", staticmethod(lambda analysis_id, countdown=0: calls.append(
        (analysis_id, countdown)) or True))
    return calls


@pytest.mark.asyncio
async def test_opened_creates_one_analysis_and_dispatches_after_commit(client, db_session, session_factory,
                                                                       monkeypatch):
    await make_repo(db_session)
    seen = []

    def dispatch(analysis_id, countdown=0):
        # The task must only be sent once the analysis row is committed and visible.
        async def check():
            async with session_factory() as s:
                return await s.get(PRAnalysis, analysis_id)
        seen.append((analysis_id, countdown))
        return True

    monkeypatch.setattr(WebhookService, "_dispatch", staticmethod(dispatch))
    resp = await post(client, pr_event("opened"), "d-1")
    assert resp.status_code == 200 and resp.json()["status"] == "processed"
    rows = await analyses(session_factory)
    assert len(rows) == 1 and rows[0].status == "pending" and rows[0].trigger == "webhook"
    assert seen == [(rows[0].id, 0)]
    assert rows[0].dispatched_at is not None


@pytest.mark.asyncio
async def test_dispatch_happens_only_after_commit(client, db_session, session_factory, monkeypatch):
    await make_repo(db_session)
    visible = []

    original_commit = type(db_session).commit
    committed = {"done": False}

    async def tracking_commit(self):
        await original_commit(self)
        committed["done"] = True

    monkeypatch.setattr(type(db_session), "commit", tracking_commit)
    monkeypatch.setattr(WebhookService, "_dispatch",
                        staticmethod(lambda analysis_id, countdown=0: visible.append(committed["done"]) or True))
    await post(client, pr_event("opened"), "d-commit")
    assert visible == [True]


@pytest.mark.asyncio
async def test_redelivery_and_reopen_do_not_duplicate_analysis(client, db_session, session_factory, dispatched):
    await make_repo(db_session)
    await post(client, pr_event("opened"), "d-1")
    dup = await post(client, pr_event("opened"), "d-1")
    assert dup.json()["status"] == "ignored" and dup.json()["reason"] == "duplicate"
    # Same commit, new delivery id (GitHub "redeliver" or reopen): no second analysis.
    await post(client, pr_event("reopened", updated="2026-12-01T10:05:00Z"), "d-2")
    await post(client, pr_event("opened", updated="2026-12-01T10:06:00Z"), "d-3")
    rows = await analyses(session_factory)
    assert len(rows) == 1
    assert len(dispatched) == 1


@pytest.mark.asyncio
async def test_synchronize_supersedes_old_head_and_delays_dispatch(client, db_session, session_factory, dispatched):
    await make_repo(db_session)
    await post(client, pr_event("opened"), "d-1")
    await post(client, pr_event("synchronize", head=NEW_HEAD, updated="2026-12-01T11:00:00Z"), "d-2")
    rows = await analyses(session_factory)
    assert [(r.head_sha, r.status) for r in rows] == [(HEAD_SHA, "superseded"), (NEW_HEAD, "pending")]
    assert dispatched[-1][1] == settings.PR_ANALYSIS_SYNC_DELAY_SECONDS


@pytest.mark.asyncio
async def test_out_of_order_event_does_not_move_head_back(client, db_session, session_factory, dispatched):
    await make_repo(db_session)
    await post(client, pr_event("synchronize", head=NEW_HEAD, updated="2026-12-01T11:00:00Z"), "d-new")
    await post(client, pr_event("synchronize", head=HEAD_SHA, updated="2026-12-01T10:00:00Z"), "d-old")
    pr = await the_pr(session_factory)
    assert pr.head_sha == NEW_HEAD
    rows = await analyses(session_factory)
    assert [r.head_sha for r in rows] == [NEW_HEAD]


@pytest.mark.asyncio
async def test_closed_cancels_active_analyses(client, db_session, session_factory, dispatched):
    await make_repo(db_session)
    await post(client, pr_event("opened"), "d-1")
    await post(client, pr_event("closed", state="closed", merged=True, updated="2026-12-01T12:00:00Z"), "d-2")
    pr = await the_pr(session_factory)
    assert pr.state == "merged"
    assert [r.status for r in await analyses(session_factory)] == ["cancelled"]


@pytest.mark.asyncio
async def test_foreign_installation_is_ignored(client, db_session, session_factory, dispatched):
    await make_repo(db_session)  # repository belongs to installation 10
    resp = await post(client, pr_event("opened", installation=999), "d-1")
    assert resp.status_code == 200
    async with session_factory() as s:
        assert (await s.execute(select(func.count(PullRequest.id)))).scalar_one() == 0
    assert dispatched == []


@pytest.mark.asyncio
async def test_drafts_and_disabled_auto_analysis(client, db_session, session_factory, dispatched, monkeypatch):
    await make_repo(db_session)
    await post(client, pr_event("opened", draft=True), "d-1")
    assert await analyses(session_factory) == []
    await post(client, pr_event("ready_for_review", updated="2026-12-01T10:10:00Z"), "d-2")
    assert len(await analyses(session_factory)) == 1

    monkeypatch.setattr(settings, "PR_ANALYSIS_AUTO", False)
    await post(client, pr_event("synchronize", head=NEW_HEAD, updated="2026-12-01T11:00:00Z"), "d-3")
    rows = await analyses(session_factory)
    assert [(r.head_sha, r.status) for r in rows] == [(HEAD_SHA, "superseded")]


@pytest.mark.asyncio
async def test_base_branch_edit_requests_new_analysis(client, db_session, session_factory, dispatched):
    await make_repo(db_session)
    await post(client, pr_event("opened"), "d-1")
    await post(client, pr_event("edited", base="f" * 40, updated="2026-12-01T10:30:00Z",
                                changes={"base": {"ref": {"from": "develop"}}}), "d-2")
    rows = await analyses(session_factory)
    assert [(r.base_sha, r.status) for r in rows] == [(BASE_SHA, "superseded"), ("f" * 40, "pending")]
    # A title-only edit does not trigger anything.
    await post(client, pr_event("edited", base="f" * 40, updated="2026-12-01T10:40:00Z",
                                changes={"title": {"from": "x"}}), "d-3")
    assert len(await analyses(session_factory)) == 2


@pytest.mark.asyncio
async def test_repository_hourly_budget_stops_automatic_analyses(client, db_session, session_factory, dispatched,
                                                                monkeypatch):
    monkeypatch.setattr(settings, "PR_ANALYSIS_REPO_HOURLY_LIMIT", 1)
    await make_repo(db_session)
    await post(client, pr_event("opened"), "d-1")
    await post(client, pr_event("synchronize", head=NEW_HEAD, updated="2026-12-01T11:00:00Z"), "d-2")
    rows = await analyses(session_factory)
    assert [(r.head_sha, r.status) for r in rows] == [(HEAD_SHA, "superseded")]
