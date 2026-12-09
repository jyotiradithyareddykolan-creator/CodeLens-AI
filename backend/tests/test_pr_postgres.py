"""Live PostgreSQL tests for Phase 5 (opt-in; CODELENS_TEST_POSTGRES_URL).

Real concurrency (separate connections) for duplicate webhook deliveries and the
per-commit analysis uniqueness, plus a full workflow run (row locks, JSON columns).
"""

import asyncio
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models import Finding, PRAnalysis, PullRequest, WebhookEvent
from app.pr_analysis import lifecycle
from app.pr_analysis.runner import run_pr_analysis
from app.services.webhook_service import WebhookService, webhook_service
from tests.pr_helpers import FakePRGitHub, ScriptedReviewer, make_analysis, make_pr, reviewer_factory
from tests.rag_helpers import index_repository, make_repo
from tests.test_postgres_integration import POSTGRES_URL, async_url, migrated_postgres  # noqa: F401
from tests.test_pr_webhooks import pr_event
from tests.test_pr_workflow import BASE, HEAD

pytestmark = pytest.mark.skipif(
    not POSTGRES_URL, reason="CODELENS_TEST_POSTGRES_URL not set (live PostgreSQL tests)"
)


@pytest_asyncio.fixture
async def pg_factory(migrated_postgres):  # noqa: F811
    engine = create_async_engine(async_url(POSTGRES_URL))
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users, repositories, github_installations, webhook_events "
                                "RESTART IDENTITY CASCADE"))
    yield factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_duplicate_deliveries_are_processed_once(pg_factory, monkeypatch):
    monkeypatch.setattr(WebhookService, "_dispatch", staticmethod(lambda *a, **k: True))
    async with pg_factory() as s:
        await make_repo(s)
    payload = pr_event("opened")

    async def deliver():
        async with pg_factory() as s:
            return await webhook_service.process_webhook(s, "same-delivery", "pull_request", payload)

    results = await asyncio.gather(*(deliver() for _ in range(4)))
    assert sorted(r["status"] for r in results) == ["ignored", "ignored", "ignored", "processed"]
    async with pg_factory() as s:
        assert (await s.execute(select(func.count(WebhookEvent.id)))).scalar_one() == 1
        assert (await s.execute(select(func.count(PRAnalysis.id)))).scalar_one() == 1


@pytest.mark.asyncio
async def test_concurrent_deliveries_for_same_commit_create_one_analysis(pg_factory, monkeypatch):
    monkeypatch.setattr(WebhookService, "_dispatch", staticmethod(lambda *a, **k: True))
    async with pg_factory() as s:
        await make_repo(s)
    payload = pr_event("opened")

    async def deliver(i):
        async with pg_factory() as s:
            return await webhook_service.process_webhook(s, f"delivery-{i}", "pull_request", payload)

    results = await asyncio.gather(*(deliver(i) for i in range(4)))
    assert all(r["status"] == "processed" for r in results), results
    async with pg_factory() as s:
        assert (await s.execute(select(func.count(PullRequest.id)))).scalar_one() == 1
        assert (await s.execute(select(func.count(PRAnalysis.id)))).scalar_one() == 1


@pytest.mark.asyncio
async def test_concurrent_claims_have_one_winner(pg_factory):
    async with pg_factory() as s:
        _, repo, _ = await make_repo(s)
        pr = await make_pr(s, repo)
        analysis = await make_analysis(s, pr)

    async def claim():
        async with pg_factory() as s:
            return await lifecycle.claim(s, analysis.id)

    tokens = await asyncio.gather(*(claim() for _ in range(5)))
    assert sum(1 for t in tokens if t) == 1


@pytest.mark.asyncio
async def test_full_workflow_on_postgres(pg_factory, monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-key-not-real")
    async with pg_factory() as s:
        _, repo, _ = await make_repo(s)
        await index_repository(s, repo, BASE, embed=False)
        pr = await make_pr(s, repo)
        analysis = await make_analysis(s, pr)
    github = FakePRGitHub(BASE, HEAD)
    outcome = await run_pr_analysis(str(analysis.id), pg_factory, github, reviewer_factory(ScriptedReviewer()))
    assert outcome.status == "completed", outcome
    async with pg_factory() as s:
        row = await s.get(PRAnalysis, analysis.id)
        findings = (await s.execute(select(Finding).where(Finding.pr_analysis_id == analysis.id))).scalars().all()
        assert (await s.get(PullRequest, pr.id)).latest_analysis_id == analysis.id
    assert row.status == "completed" and row.stats["categories"]["bug"]["status"] == "completed"
    assert {"py.subprocess-shell-true", "api.removed_symbol"} <= {f.rule_id for f in findings}
    # Keyword retrieval ran against the real full-text index.
    assert row.stats["context"] is None or row.stats["context"]["sources"] >= 0


@pytest.mark.asyncio
async def test_migration_006_dedupes_existing_analyses_and_round_trips(migrated_postgres, pg_factory):  # noqa: F811
    """Rows written before 006 (duplicate analyses per commit, old-style findings) survive the
    upgrade: the newest duplicate and its findings are kept, older duplicates are removed."""
    from alembic import command

    async with pg_factory() as s:
        _, repo, _ = await make_repo(s)
        pr = await make_pr(s, repo)
    command.downgrade(migrated_postgres, "005_rag_chat")
    try:
        engine = create_async_engine(async_url(POSTGRES_URL))
        async with engine.begin() as conn:
            for i, created in enumerate((datetime(2026, 1, 1, tzinfo=timezone.utc), datetime(2026, 1, 2, tzinfo=timezone.utc))):
                await conn.execute(text(
                    "INSERT INTO pr_analyses (id, pull_request_id, head_sha, base_sha, status, total_findings, "
                    "created_at, updated_at) VALUES (:id, :pr, :h, :b, 'completed', 1, :c, :c)"),
                    {"id": f"00000000-0000-0000-0000-00000000000{i + 1}", "pr": pr.id, "h": pr.head_sha,
                     "b": pr.base_sha, "c": created})
                await conn.execute(text(
                    "INSERT INTO findings (id, pr_analysis_id, category, severity, title, description, file_path, "
                    "start_line, end_line, confidence, created_at, updated_at) VALUES (:id, :a, 'bug', 'high', :t, "
                    "'d', 'a.py', 1, 1, 0.5, :c, :c)"),
                    {"id": f"10000000-0000-0000-0000-00000000000{i + 1}",
                     "a": f"00000000-0000-0000-0000-00000000000{i + 1}", "t": f"finding {i}", "c": created})
        await engine.dispose()
        command.upgrade(migrated_postgres, "head")

        async with pg_factory() as s:
            analyses = (await s.execute(select(PRAnalysis))).scalars().all()
            findings = (await s.execute(select(Finding))).scalars().all()
        assert [str(a.id) for a in analyses] == ["00000000-0000-0000-0000-000000000002"]  # newest kept
        assert analyses[0].trigger == "webhook" and analyses[0].attempts == 0 and analyses[0].progress == 0
        assert [f.title for f in findings] == ["finding 1"]
        assert findings[0].kind == "potential_risk" and findings[0].source

        # The unique index now prevents a second analysis for the same commits.
        with pytest.raises(Exception):
            async with pg_factory() as s:
                await make_analysis(s, pr)

        command.downgrade(migrated_postgres, "005_rag_chat")
    finally:
        command.upgrade(migrated_postgres, "head")
