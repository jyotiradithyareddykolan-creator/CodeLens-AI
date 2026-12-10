"""Live PostgreSQL tests for the Phase 6 graph (opt-in; CODELENS_TEST_POSTGRES_URL).

Concurrent snapshots of one repository (separate connections) and the migration 007
backfill of rows written before Phase 6.
"""

import asyncio
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models import Dependency, IndexedFile, Repository
from tests.graph_helpers import C1, C2, C3, PY_FILES, TS_FILES, apply, edges, normalized
from tests.test_postgres_integration import POSTGRES_URL, async_url, migrated_postgres  # noqa: F401
from tests.test_store import make_repo

pytestmark = pytest.mark.skipif(
    not POSTGRES_URL, reason="CODELENS_TEST_POSTGRES_URL not set (live PostgreSQL tests)"
)
FILES = {**PY_FILES, **TS_FILES}


@pytest_asyncio.fixture
async def pg_factory(migrated_postgres):  # noqa: F811
    engine = create_async_engine(async_url(POSTGRES_URL))
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users, repositories, github_installations RESTART IDENTITY CASCADE"))
    yield factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_snapshots_never_mix_commits(pg_factory):
    async with pg_factory() as s:
        repo_id = await make_repo(s)
        await apply(s, repo_id, FILES, C1)
    v2 = dict(FILES)
    v2["pkg/util.py"] = PY_FILES["pkg/util.py"].replace("def fmt", "def fmt2")
    v3 = dict(FILES)
    v3["pkg/other.py"] = "def helper():\n    return 3\n\n\ndef fmt():\n    return 4\n"

    async def snapshot(files, commit):
        async with pg_factory() as s:
            await apply(s, repo_id, files, commit)

    await asyncio.gather(snapshot(v2, C2), snapshot(v3, C3))
    async with pg_factory() as s:
        repo = await s.get(Repository, repo_id)
        assert repo.graph_commit_sha == repo.last_indexed_commit and repo.graph_status == "ready"
        winner = v2 if repo.last_indexed_commit == C2 else v3
        final = normalized(await edges(s, repo_id))
        other_id = await make_repo(s, 9)
        await apply(s, other_id, winner, repo.last_indexed_commit)
        assert final == normalized(await edges(s, other_id))


@pytest.mark.asyncio
async def test_migration_007_backfills_existing_rows_and_round_trips(migrated_postgres, pg_factory):  # noqa: F811
    from alembic import command

    async with pg_factory() as s:
        repo_id = await make_repo(s)
    command.downgrade(migrated_postgres, "006_pr_analysis")
    try:
        engine = create_async_engine(async_url(POSTGRES_URL))
        files = {"src/app.py": uuid.uuid4(), "src/util.py": uuid.uuid4(), "tests/test_app.py": uuid.uuid4()}
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE repositories SET is_indexed = true WHERE id = :r"), {"r": repo_id})
            for path, file_id in files.items():
                await conn.execute(text(
                    "INSERT INTO indexed_files (id, repository_id, file_path, language, size_bytes, file_hash, "
                    "is_deleted, line_count, has_parse_errors, created_at, updated_at) VALUES "
                    "(:id, :r, :p, 'python', 1, 'x', false, 1, false, now(), now())"),
                    {"id": file_id, "r": repo_id, "p": path})
            for name, module, target in (("util", "util", files["src/util.py"]), ("os", "os", None),
                                         ("x", ".missing", None)):
                await conn.execute(text(
                    "INSERT INTO dependencies (id, repository_id, source_file_id, target_file_id, source_name, "
                    "target_name, relationship_type, created_at, updated_at) VALUES "
                    "(:id, :r, :s, :t, :n, :m, 'IMPORTS', now(), now())"),
                    {"id": uuid.uuid4(), "r": repo_id, "s": files["src/app.py"], "t": target, "n": name, "m": module})
        await engine.dispose()
        command.upgrade(migrated_postgres, "head")

        async with pg_factory() as s:
            states = dict((await s.execute(
                select(Dependency.target_name, Dependency.resolution).where(Dependency.repository_id == repo_id)
            )).all())
            assert states == {"util": "resolved", "os": "external", ".missing": "unresolved"}
            tests = dict((await s.execute(select(IndexedFile.file_path, IndexedFile.is_test))).all())
            assert tests == {"src/app.py": False, "src/util.py": False, "tests/test_app.py": True}
            repo = await s.get(Repository, repo_id)
            assert repo.graph_status == "needs_rebuild" and repo.graph_commit_sha is None

        command.downgrade(migrated_postgres, "006_pr_analysis")
    finally:
        command.upgrade(migrated_postgres, "head")


@pytest.mark.asyncio
async def test_graph_reads_run_in_a_repeatable_read_snapshot(pg_factory):
    from app.graph import queries
    from app.graph.impact import analyze_impact
    from app.graph.schemas import ImpactRequest

    async with pg_factory() as s:
        repo_id = await make_repo(s)
        await apply(s, repo_id, FILES, C1)
    async with pg_factory() as s:
        repo = await s.get(Repository, repo_id)
        await queries.begin_snapshot_read(s)
        level = (await s.execute(text("SHOW transaction_isolation"))).scalar_one()
        assert level == "repeatable read"
        await s.refresh(repo)
        result = await analyze_impact(s, repo, ImpactRequest(targets=[{"file_path": "pkg/util.py",
                                                                        "qualified_name": "fmt"}]))
        assert {i.node.key for i in result.items} == {"app/service.py::run"}
        assert [t.node.key for t in result.tests] == ["tests/test_util.py::test_fmt"]
        center = await queries.locate(s, repo.id, "pkg/models.py", "Base.check")
        hood = await queries.neighborhood(s, repo, center, "up", 2, set(queries.ALL_TYPES), True)
        assert "app/service.py::run" in {n.key for n in hood.nodes}
        found = await queries.search(s, repo, "fmt", None, 0, 10)
        assert found.items[0].key == "pkg/util.py::fmt"
