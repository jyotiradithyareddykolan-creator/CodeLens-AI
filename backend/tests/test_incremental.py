"""Phase 7: efficient, commit-consistent incremental indexing.

Fake GitHub (in-memory, content-addressed commits), mocked Gemini HTTP, real parsing,
chunking, persistence and dependency graph on SQLite and (when configured) PostgreSQL.
"""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, update

import app.indexing.pipeline as pipeline_module
from app.core.config import settings
from app.indexing.jobs import request_indexing, utcnow
from app.indexing.pipeline import IndexingPipeline
from app.models import ChunkEmbedding, CodeChunk, CodeSymbol, Dependency, IndexedFile, IndexingJob, Repository
from app.services.github_service import GitHubNotFoundError
from app.workers import tasks
from tests.helpers import make_user_with_installation
from tests.test_pipeline import (  # noqa: F401  (fixtures)
    FakeGemini,
    FakeGitHub,
    backend,
    count,
    db_session,
    embedder_for,
    job_row,
    pg_factory,
    postgres_schema,
    queue,
    session_factory,
    setup_repo,
)

C1, C2, C3, C4 = "1" * 40, "2" * 40, "3" * 40, "4" * 40

BASE = {
    "pkg/util.py": "def helper():\n    return 42\n\n\ndef other():\n    return 1\n",
    "pkg/main.py": "from pkg.util import helper\n\n\ndef main():\n    return helper()\n",
    "pkg/models.py": "class Base:\n    def save(self):\n        return True\n",
    "pkg/user.py": "from pkg.models import Base\n\n\nclass User(Base):\n    def name(self):\n        return 'u'\n",
    "web/x.ts": "export const x = 1;\n",
    "web/index.ts": 'import { x } from "./x";\nexport const run = () => x;\n',
    "tests/test_util.py": "from pkg.util import helper\n\n\ndef test_helper():\n    assert helper() == 42\n",
}


class RefGitHub(FakeGitHub):
    """FakeGitHub with several refs (branches) and dispatch capture."""

    def __init__(self, commits, refs=None, branch="main"):
        super().__init__(commits, branch)
        self.refs = refs or {branch: self.head}

    async def resolve_commit_sha(self, inst, owner, repo, ref):
        return self.refs[ref]


class Counter:
    """Counts real parse_file calls made by the pipeline."""

    def __init__(self, monkeypatch):
        self.paths = []
        real = pipeline_module.parse_file

        def counting(path, language, text):
            self.paths.append(path)
            return real(path, language, text)

        monkeypatch.setattr(pipeline_module, "parse_file", counting)


def make_pipeline(session_factory, github, embedder=None, dispatched=None):
    sent = dispatched if dispatched is not None else []
    return IndexingPipeline(session_factory, github, embedder or (lambda: None),
                            dispatch=lambda job_id: sent.append(job_id) or f"task-{job_id}")


async def index_at(session_factory, db_session, repo, pipeline, github, commit, **kw):
    github.head = commit
    github.refs = {**getattr(github, "refs", {}), github.branch: commit}
    job_id = await queue(db_session, repo, **kw)
    outcome = await pipeline.run(job_id)
    return outcome, await job_row(session_factory, job_id)


async def snapshot(session_factory, repo_id):
    """Comparable view of the published snapshot (files, chunks, graph edges)."""
    async with session_factory() as s:
        files = {p: h for p, h in (await s.execute(select(IndexedFile.file_path, IndexedFile.file_hash)
                                                   .where(IndexedFile.repository_id == repo_id))).all()}
        paths = {i: p for i, p in (await s.execute(select(IndexedFile.id, IndexedFile.file_path)
                                                   .where(IndexedFile.repository_id == repo_id))).all()}
        symbols = {i: q for i, q in (await s.execute(select(CodeSymbol.id, CodeSymbol.qualified_name)
                                                     .where(CodeSymbol.repository_id == repo_id))).all()}
        deps = (await s.execute(select(Dependency).where(Dependency.repository_id == repo_id))).scalars().all()
        chunk_commits = set((await s.execute(select(CodeChunk.commit_sha)
                                             .where(CodeChunk.repository_id == repo_id))).scalars())
        repo = await s.get(Repository, repo_id)
    edges = sorted(
        (d.relationship_type, paths[d.source_file_id], d.source_name, d.target_name, d.resolution,
         d.target_path, paths.get(d.target_file_id), symbols.get(d.target_symbol_id), d.target_qualified_name,
         bool(d.is_test_source))
        for d in deps
    )
    dangling = [d for d in deps if d.source_file_id not in paths
                or (d.target_file_id is not None and d.target_file_id not in paths)
                or (d.target_symbol_id is not None and d.target_symbol_id not in symbols)]
    return {"files": files, "edges": edges, "dangling": dangling, "chunk_commits": chunk_commits, "repo": repo}


# ------------------------------------------------------------------ partial re-indexing

@pytest.mark.asyncio
async def test_a_single_file_change_downloads_and_parses_only_that_file(db_session, session_factory, monkeypatch):
    repo = await setup_repo(db_session)
    v2 = {**BASE, "pkg/util.py": BASE["pkg/util.py"].replace("42", "43")}
    github, gemini = FakeGitHub({C1: BASE, C2: v2}), FakeGemini()
    pipeline = make_pipeline(session_factory, github, embedder_for(gemini))
    parsed = Counter(monkeypatch)

    _, first = await index_at(session_factory, db_session, repo, pipeline, github, C1)
    assert first.mode == "initial" and len(parsed.paths) == len(BASE)
    chunks_before = await count(session_factory, CodeChunk)
    fetches, texts = len(github.blob_fetches), gemini.texts

    parsed.paths.clear()
    outcome, job = await index_at(session_factory, db_session, repo, pipeline, github, C2)
    assert outcome.status == "succeeded" and job.mode == "incremental"
    assert parsed.paths == ["pkg/util.py"]
    assert len(github.blob_fetches) - fetches == 1
    s = job.stats
    assert (s["files_modified"], s["files_added"], s["files_deleted"], s["files_unchanged"]) == (1, 0, 0, 6)
    assert s["files_parsed"] == 1 and s["files_downloaded"] == 1 and s["files_not_parsed"] == 6
    # util.py has two function chunks; only the changed one is embedded again.
    assert s["chunks_created"] == 2 and s["embeddings_generated"] == gemini.texts - texts == 1
    assert s["chunks_reused"] == chunks_before - 2
    assert s["embeddings_reused"] == chunks_before - 1
    assert s["embedding_api_calls"] == 1 and s["duration_ms"] >= 0 and "processing_ms" in s["timings"]


@pytest.mark.asyncio
async def test_rerunning_the_same_commit_is_a_genuine_noop(db_session, session_factory, monkeypatch):
    repo = await setup_repo(db_session)
    github, gemini = FakeGitHub({C1: BASE}), FakeGemini()
    pipeline = make_pipeline(session_factory, github, embedder_for(gemini))
    await index_at(session_factory, db_session, repo, pipeline, github, C1)
    before = await snapshot(session_factory, repo.id)
    async with session_factory() as s:
        dep_ids = set((await s.execute(select(Dependency.id))).scalars())
        indexed_at = (await s.get(Repository, repo.id)).last_indexed_at
    fetches, texts, requests = len(github.blob_fetches), gemini.texts, gemini.batches
    parsed = Counter(monkeypatch)

    outcome, job = await index_at(session_factory, db_session, repo, pipeline, github, C1)
    assert outcome.status == "succeeded" and job.mode == "noop"
    assert parsed.paths == [] and len(github.blob_fetches) == fetches
    assert gemini.texts == texts and gemini.batches == requests
    assert job.stats["embeddings_generated"] == 0 and job.stats["graph_edges_created"] == 0
    after = await snapshot(session_factory, repo.id)
    assert after["files"] == before["files"] and after["edges"] == before["edges"]
    async with session_factory() as s:
        assert set((await s.execute(select(Dependency.id))).scalars()) == dep_ids  # no rows recreated
        repo_row = await s.get(Repository, repo.id)
        assert repo_row.last_indexed_at == indexed_at and repo_row.last_indexed_commit == C1


@pytest.mark.asyncio
async def test_a_new_commit_without_file_changes_only_advances_the_commit(db_session, session_factory, monkeypatch):
    repo = await setup_repo(db_session)
    github = FakeGitHub({C1: BASE, C2: dict(BASE)})
    pipeline = make_pipeline(session_factory, github)
    await index_at(session_factory, db_session, repo, pipeline, github, C1)
    parsed = Counter(monkeypatch)
    _, job = await index_at(session_factory, db_session, repo, pipeline, github, C2)
    assert job.mode == "incremental" and parsed.paths == [] and job.stats["graph_mode"] == "unchanged"
    snap = await snapshot(session_factory, repo.id)
    assert snap["repo"].last_indexed_commit == snap["repo"].graph_commit_sha == C2
    assert snap["chunk_commits"] == {C2}


@pytest.mark.asyncio
async def test_identical_rename_moves_rows_without_downloading_and_keeps_the_graph(db_session, session_factory,
                                                                                    monkeypatch):
    repo = await setup_repo(db_session)
    v2 = dict(BASE)
    v2["lib/tools.py"] = v2.pop("pkg/util.py")  # moved to another directory, same content
    v2["pkg/main.py"] = "from lib.tools import helper\n\n\ndef main():\n    return helper()\n"
    v2["tests/test_util.py"] = "from lib.tools import helper\n\n\ndef test_helper():\n    assert helper() == 42\n"
    github, gemini = FakeGitHub({C1: BASE, C2: v2}), FakeGemini()
    pipeline = make_pipeline(session_factory, github, embedder_for(gemini))
    await index_at(session_factory, db_session, repo, pipeline, github, C1)
    async with session_factory() as s:
        util = (await s.execute(select(IndexedFile).where(IndexedFile.file_path == "pkg/util.py"))).scalar_one()
        util_id = util.id
        chunk_ids = set((await s.execute(select(CodeChunk.id).where(CodeChunk.file_id == util_id))).scalars())
    parsed = Counter(monkeypatch)
    fetches, texts = len(github.blob_fetches), gemini.texts

    _, job = await index_at(session_factory, db_session, repo, pipeline, github, C2)
    assert job.status == "succeeded"
    assert sorted(parsed.paths) == ["pkg/main.py", "tests/test_util.py"]  # not the moved file
    assert len(github.blob_fetches) - fetches == 2
    assert job.stats["files_renamed"] == 1 and job.stats["files_moved_without_parsing"] == 1
    assert job.stats["renames"] == [{"from": "pkg/util.py", "to": "lib/tools.py", "identical": True,
                                     "source": "blob"}]
    async with session_factory() as s:
        moved = (await s.execute(select(IndexedFile).where(IndexedFile.file_path == "lib/tools.py"))).scalar_one()
        assert moved.id == util_id
        assert set((await s.execute(select(CodeChunk.id).where(CodeChunk.file_id == util_id))).scalars()) == chunk_ids
    # The path is part of the embedded title: the 2 moved chunks are embedded again, plus
    # the changed import chunk of each importer (their function chunks are unchanged: reused).
    assert gemini.texts - texts == job.stats["embeddings_generated"] == 2 + 2
    snap = await snapshot(session_factory, repo.id)
    calls = {(e[1], e[3]): e for e in snap["edges"] if e[0] == "CALLS"}
    assert calls[("pkg/main.py", "helper")][4] == "resolved"
    assert calls[("pkg/main.py", "helper")][5:8] == ("lib/tools.py", "lib/tools.py", "helper")
    assert calls[("tests/test_util.py", "helper")][4] == "resolved"
    assert not snap["dangling"] and "pkg/util.py" not in snap["files"]
    assert await count(session_factory, ChunkEmbedding) == len({k for k in await _keys(session_factory)})


async def _keys(session_factory):
    async with session_factory() as s:
        return list((await s.execute(select(CodeChunk.embedding_key))).scalars())


@pytest.mark.asyncio
async def test_rename_with_modification_uses_github_rename_detection(db_session, session_factory, monkeypatch):
    repo = await setup_repo(db_session)
    v2 = dict(BASE)
    v2.pop("pkg/models.py")
    v2["pkg/base_models.py"] = "class Base:\n    def save(self):\n        return False\n"
    v2["pkg/user.py"] = BASE["pkg/user.py"].replace("pkg.models", "pkg.base_models")
    github = FakeGitHub({C1: BASE, C2: v2})
    github.renames[(C1, C2)] = [("pkg/models.py", "pkg/base_models.py")]
    pipeline = make_pipeline(session_factory, github)
    await index_at(session_factory, db_session, repo, pipeline, github, C1)
    parsed = Counter(monkeypatch)
    _, job = await index_at(session_factory, db_session, repo, pipeline, github, C2)
    assert github.compares == [(C1, C2)]
    assert job.stats["renames"] == [{"from": "pkg/models.py", "to": "pkg/base_models.py", "identical": False,
                                     "source": "compare"}]
    assert sorted(parsed.paths) == ["pkg/base_models.py", "pkg/user.py"]
    snap = await snapshot(session_factory, repo.id)
    assert "pkg/models.py" not in snap["files"] and not snap["dangling"]
    inherits = [e for e in snap["edges"] if e[0] == "INHERITS"]
    assert inherits and inherits[0][4] == "resolved" and inherits[0][6] == "pkg/base_models.py"


@pytest.mark.asyncio
async def test_deleted_files_lose_every_derived_row(db_session, session_factory):
    repo = await setup_repo(db_session)
    v2 = {k: v for k, v in BASE.items() if k != "pkg/models.py"}
    github = FakeGitHub({C1: BASE, C2: v2})
    pipeline = make_pipeline(session_factory, github)
    await index_at(session_factory, db_session, repo, pipeline, github, C1)
    async with session_factory() as s:
        file_id = (await s.execute(select(IndexedFile.id).where(IndexedFile.file_path == "pkg/models.py"))).scalar_one()
    _, job = await index_at(session_factory, db_session, repo, pipeline, github, C2)
    assert job.files_deleted == 1 and job.stats["files_deleted"] == 1
    async with session_factory() as s:
        for model, column in ((CodeChunk, CodeChunk.file_id), (CodeSymbol, CodeSymbol.file_id),
                              (Dependency, Dependency.source_file_id)):
            assert (await s.execute(select(model).where(column == file_id))).first() is None
    snap = await snapshot(session_factory, repo.id)
    assert not snap["dangling"]
    inherits = [e for e in snap["edges"] if e[0] == "INHERITS"]
    assert inherits[0][4] != "resolved"  # User(Base) lost its base class


# ------------------------------------------------------------------ embeddings

@pytest.mark.asyncio
async def test_embedding_model_change_invalidates_incompatible_vectors(db_session, session_factory):
    repo = await setup_repo(db_session)
    github, gemini = FakeGitHub({C1: BASE}), FakeGemini()
    import httpx

    from app.indexing.embeddings import GeminiEmbedder
    from app.models.indexing import EMBEDDING_DIMENSIONS

    async def no_sleep(_):
        return None

    old_model = make_pipeline(session_factory, github, embedder_for(gemini))
    await index_at(session_factory, db_session, repo, old_model, github, C1)
    chunks = await count(session_factory, CodeChunk)
    texts = gemini.texts

    new_embedder = lambda: GeminiEmbedder(api_key="k", model="gemini-embedding-001",  # noqa: E731
                                          dimensions=EMBEDDING_DIMENSIONS, batch_size=50,
                                          transport=httpx.MockTransport(gemini), sleep=no_sleep)
    new_model = make_pipeline(session_factory, github, new_embedder)
    _, job = await index_at(session_factory, db_session, repo, new_model, github, C1)
    assert job.mode == "incremental"  # same commit, but every vector had to be replaced
    assert gemini.texts - texts == job.stats["embeddings_generated"] == chunks
    assert job.stats["embeddings_reused"] == 0 and job.stats["files_parsed"] == 0
    async with session_factory() as s:
        models = set((await s.execute(select(ChunkEmbedding.model))).scalars())
    assert models == {"gemini-embedding-001"}  # old vectors no chunk references were removed
    # A third run with the new model is a no-op.
    _, again = await index_at(session_factory, db_session, repo, new_model, github, C1)
    assert again.mode == "noop" and again.stats["embeddings_generated"] == 0


@pytest.mark.asyncio
async def test_a_stored_vector_with_another_configuration_is_never_reused(db_session, session_factory):
    from app.indexing.store import existing_embedding_keys, save_embeddings
    from app.models.indexing import EMBEDDING_DIMENSIONS

    repo = await setup_repo(db_session)
    async with session_factory() as s:
        await save_embeddings(s, repo.id, "other-model", EMBEDDING_DIMENSIONS, [("k1", [1.0] * EMBEDDING_DIMENSIONS)])
        await s.commit()
        assert await existing_embedding_keys(s, repo.id, ["k1"]) == {"k1"}
        assert await existing_embedding_keys(s, repo.id, ["k1"], model="gemini-embedding-2",
                                             dimensions=EMBEDDING_DIMENSIONS) == set()


@pytest.mark.asyncio
async def test_embedding_cache_is_per_repository(db_session, session_factory):
    _, installation, _ = await make_user_with_installation(db_session, 78, "other", 7778)
    github, gemini = FakeGitHub({C1: BASE}), FakeGemini()
    pipeline = make_pipeline(session_factory, github, embedder_for(gemini))
    first = await setup_repo(db_session)
    await index_at(session_factory, db_session, first, pipeline, github, C1)
    texts = gemini.texts
    second = Repository(installation_id=installation.id, github_repo_id=556, name="r2", owner="other",
                        full_name="other/r2")
    db_session.add(second)
    await db_session.commit()
    await index_at(session_factory, db_session, second, pipeline, github, C1)
    assert gemini.texts - texts == texts  # identical code in another tenant: nothing shared


@pytest.mark.asyncio
async def test_forced_full_rebuild_reparses_everything_but_reuses_embeddings(db_session, session_factory, monkeypatch):
    repo = await setup_repo(db_session)
    github, gemini = FakeGitHub({C1: BASE}), FakeGemini()
    pipeline = make_pipeline(session_factory, github, embedder_for(gemini))
    await index_at(session_factory, db_session, repo, pipeline, github, C1)
    parsed = Counter(monkeypatch)
    texts = gemini.texts
    _, job = await index_at(session_factory, db_session, repo, pipeline, github, C1, force_full=True)
    assert job.mode == "full" and len(parsed.paths) == len(BASE)
    assert job.stats["full_reconciliation"] and gemini.texts == texts
    assert job.stats["embeddings_generated"] == 0 and job.stats["embeddings_reused"] > 0


@pytest.mark.asyncio
async def test_pipeline_version_bump_reprocesses_stored_files(db_session, session_factory, monkeypatch):
    repo = await setup_repo(db_session)
    github = FakeGitHub({C1: BASE})
    pipeline = make_pipeline(session_factory, github)
    await index_at(session_factory, db_session, repo, pipeline, github, C1)
    monkeypatch.setattr(pipeline_module, "INDEX_PIPELINE_VERSION", 2)  # parse/chunk output changed
    parsed = Counter(monkeypatch)
    _, job = await index_at(session_factory, db_session, repo, pipeline, github, C1)
    assert len(parsed.paths) == len(BASE) and job.stats["files_reprocessed"] == len(BASE)
    async with session_factory() as s:
        assert set((await s.execute(select(IndexedFile.index_version))).scalars()) == {2}


# ------------------------------------------------------------------ commits, branches, jobs

@pytest.mark.asyncio
async def test_a_newer_push_supersedes_a_running_job_and_its_work_is_reused(db_session, session_factory):
    repo = await setup_repo(db_session)
    v2 = {**BASE, "pkg/util.py": BASE["pkg/util.py"].replace("42", "43")}
    v3 = {**v2, "web/x.ts": "export const x = 3;\n"}
    github, gemini = FakeGitHub({C1: BASE, C2: v2, C3: v3}), FakeGemini()
    dispatched = []
    pipeline = make_pipeline(session_factory, github, embedder_for(gemini), dispatched)
    await index_at(session_factory, db_session, repo, pipeline, github, C1)

    b = await tasks.request_push_reindex(str(repo.id), C2, session_factory=session_factory)
    pushed = []

    async def push_c_during_b():
        if not pushed:  # commit C arrives while B is being indexed
            pushed.append(await tasks.request_push_reindex(str(repo.id), C3, session_factory=session_factory))

    github.on_tree = push_c_during_b
    outcome = await pipeline.run(uuid.UUID(b["job_id"]))
    github.on_tree = None
    assert pushed[0]["status"] == "busy"
    assert outcome.status == "superseded" and outcome.successor_job_id
    old = await job_row(session_factory, uuid.UUID(b["job_id"]))
    assert old.status == "superseded" and str(old.superseded_by_id) == outcome.successor_job_id
    assert dispatched == [uuid.UUID(outcome.successor_job_id)]
    snap = await snapshot(session_factory, repo.id)
    assert snap["repo"].last_indexed_commit == C1  # B was never published

    successor = await job_row(session_factory, uuid.UUID(outcome.successor_job_id))
    assert (successor.status, successor.commit_sha, successor.base_commit_sha) == ("queued", C3, C1)
    assert (await pipeline.run(successor.id)).status == "succeeded"
    done = await job_row(session_factory, successor.id)
    assert done.stats["files_modified"] == 2  # B and C consolidated into one change set
    snap = await snapshot(session_factory, repo.id)
    assert snap["repo"].last_indexed_commit == snap["repo"].graph_commit_sha == C3
    assert snap["repo"].target_commit_sha is None and snap["chunk_commits"] == {C3}


@pytest.mark.asyncio
async def test_a_job_superseded_at_publish_time_does_not_publish(db_session, session_factory, monkeypatch):
    repo = await setup_repo(db_session)
    github = FakeGitHub({C1: BASE, C2: {**BASE, "web/x.ts": "export const x = 2;\n"}})
    pipeline = make_pipeline(session_factory, github)
    b = await tasks.request_push_reindex(str(repo.id), C1, session_factory=session_factory)
    real = pipeline._embed

    async def embed_then_push(*args, **kwargs):
        result = await real(*args, **kwargs)
        async with session_factory() as s:  # the target moves after the last checkpoint
            await s.execute(update(Repository).where(Repository.id == repo.id).values(
                target_commit_sha=C2, target_requested_at=utcnow() + timedelta(seconds=1)))
            await s.commit()
        return result

    monkeypatch.setattr(pipeline, "_embed", embed_then_push)

    async def lenient(job_id, ctx, pinned, **values):  # skip the pre-publish checkpoint check
        await pipeline._update_job(job_id, **values)

    monkeypatch.setattr(pipeline, "_checkpoint", lenient)
    outcome = await pipeline.run(uuid.UUID(b["job_id"]))
    assert outcome.status == "superseded"
    async with session_factory() as s:
        r = await s.get(Repository, repo.id)
        assert r.last_indexed_commit is None and not r.is_indexed


@pytest.mark.asyncio
async def test_an_old_worker_that_lost_its_lease_cannot_overwrite_newer_data(db_session, session_factory):
    repo = await setup_repo(db_session)
    v2 = {**BASE, "web/x.ts": "export const x = 2;\n"}
    github = FakeGitHub({C1: BASE, C2: v2})
    github.head = C2
    job_id = await queue(db_session, repo, commit_sha=C1)
    old_worker = make_pipeline(session_factory, github)
    new_worker = make_pipeline(session_factory, github)
    state = {}

    async def stall_then_crash_takeover():
        if state:
            return
        state["paused"] = True
        # The lease of the stalled worker expires; a redelivered task takes the job over
        # and publishes, while the old worker is still running.
        async with session_factory() as s:
            await s.execute(update(IndexingJob).where(IndexingJob.id == job_id)
                            .values(lease_expires_at=utcnow() - timedelta(seconds=1)))
            await s.commit()
        state["new"] = await new_worker.run(job_id)

    github.on_tree = stall_then_crash_takeover
    old = await old_worker.run(job_id)
    assert state["new"].status == "succeeded"
    assert old.status == "skipped" and old.message == "lease lost"
    job = await job_row(session_factory, job_id)
    assert job.status == "succeeded" and job.attempts == 2 and job.lease_token is None
    snap = await snapshot(session_factory, repo.id)
    assert snap["repo"].last_indexed_commit == C1 and not snap["dangling"]


@pytest.mark.asyncio
async def test_a_crashed_workers_job_is_taken_over_only_after_its_lease_expires(db_session, session_factory):
    repo = await setup_repo(db_session)
    github = FakeGitHub({C1: BASE})
    job_id = await queue(db_session, repo)
    async with session_factory() as s:  # a worker claimed it and died
        await s.execute(update(IndexingJob).where(IndexingJob.id == job_id).values(
            status="running", attempts=1, lease_token="dead", lease_expires_at=utcnow() + timedelta(minutes=5)))
        await s.commit()
    pipeline = make_pipeline(session_factory, github)
    assert (await pipeline.run(job_id)).status == "skipped"  # lease still valid: duplicate message
    async with session_factory() as s:
        await s.execute(update(IndexingJob).where(IndexingJob.id == job_id)
                        .values(lease_expires_at=utcnow() - timedelta(seconds=1)))
        await s.commit()
    assert (await pipeline.run(job_id)).status == "succeeded"  # redelivered after the crash
    job = await job_row(session_factory, job_id)
    assert job.attempts == 2 and job.status == "succeeded"


@pytest.mark.asyncio
async def test_snapshot_published_by_someone_else_meanwhile_forces_a_retry(db_session, session_factory,
                                                                              monkeypatch):
    repo = await setup_repo(db_session)
    github = FakeGitHub({C1: BASE, C2: {**BASE, "web/x.ts": "export const x = 2;\n"}})
    pipeline = make_pipeline(session_factory, github)
    await index_at(session_factory, db_session, repo, pipeline, github, C1)
    job_id = await queue(db_session, repo, commit_sha=C2)
    real = pipeline._embed

    async def embed_then_concurrent_publish(*args, **kwargs):
        result = await real(*args, **kwargs)  # the change set was computed against C1
        async with session_factory() as s:
            await s.execute(update(Repository).where(Repository.id == repo.id).values(last_indexed_commit=C4))
            await s.commit()
        return result

    monkeypatch.setattr(pipeline, "_embed", embed_then_concurrent_publish)
    outcome = await pipeline.run(job_id)
    assert outcome.status == "retry" and "snapshot changed" in outcome.message
    async with session_factory() as s:
        assert (await s.get(Repository, repo.id)).last_indexed_commit == C4  # untouched


@pytest.mark.asyncio
async def test_failure_while_publishing_rolls_back_to_the_last_good_snapshot(db_session, session_factory,
                                                                              monkeypatch):
    repo = await setup_repo(db_session)
    v2 = {**BASE, "pkg/util.py": "def helper():\n    return 0\n"}
    github = FakeGitHub({C1: BASE, C2: v2})
    pipeline = make_pipeline(session_factory, github)
    await index_at(session_factory, db_session, repo, pipeline, github, C1)
    before = await snapshot(session_factory, repo.id)

    import app.indexing.store as store

    async def broken_graph(*a, **k):
        raise RuntimeError("graph build crashed")

    monkeypatch.setattr(store, "update_graph", broken_graph)
    outcome, job = await index_at(session_factory, db_session, repo, pipeline, github, C2)
    assert outcome.status == "failed" and job.status == "failed" and "RuntimeError" in job.error_message
    after = await snapshot(session_factory, repo.id)
    assert after["files"] == before["files"] and after["edges"] == before["edges"]
    assert after["chunk_commits"] == {C1}
    assert (after["repo"].last_indexed_commit, after["repo"].graph_commit_sha) == (C1, C1)
    assert after["repo"].indexing_status == "indexed"


@pytest.mark.asyncio
async def test_branch_switch_indexes_the_requested_ref_and_records_it(db_session, session_factory, monkeypatch):
    repo = await setup_repo(db_session)
    feature = {**BASE, "pkg/feature.py": "def flag():\n    return True\n"}
    github = RefGitHub({C1: BASE, C3: feature}, refs={"main": C1, "feature/x": C3})
    pipeline = make_pipeline(session_factory, github)
    job = await queue(db_session, repo)
    await pipeline.run(job)
    async with session_factory() as s:
        assert (await s.get(Repository, repo.id)).indexed_ref == "main"
    parsed = Counter(monkeypatch)
    job_id = await queue(db_session, repo, requested_ref="feature/x")
    assert (await pipeline.run(job_id)).status == "succeeded"
    done = await job_row(session_factory, job_id)
    assert done.commit_sha == C3 and parsed.paths == ["pkg/feature.py"]
    async with session_factory() as s:
        r = await s.get(Repository, repo.id)
        assert (r.indexed_ref, r.last_indexed_commit, r.graph_commit_sha) == ("feature/x", C3, C3)


@pytest.mark.asyncio
async def test_force_push_falls_back_to_reconciliation_without_reprocessing_unchanged_files(
        db_session, session_factory, monkeypatch):
    repo = await setup_repo(db_session)
    rewritten = {k: v for k, v in BASE.items() if k != "web/x.ts"}
    rewritten["web/y.ts"] = "export const y = 9;\n"
    github = FakeGitHub({C1: BASE, C2: rewritten})
    pipeline = make_pipeline(session_factory, github)
    await index_at(session_factory, db_session, repo, pipeline, github, C1)
    del github.commits[C1]  # history rewritten: the old commit is gone
    parsed = Counter(monkeypatch)
    _, job = await index_at(session_factory, db_session, repo, pipeline, github, C2)
    assert job.status == "succeeded" and parsed.paths == ["web/y.ts"]
    meta = job.stats["change_detection"]
    assert meta["rename_detection"] == "base_missing" and job.stats["full_reconciliation"]
    assert "force-push" in meta["reason"]
    snap = await snapshot(session_factory, repo.id)
    assert "web/x.ts" not in snap["files"] and snap["repo"].last_indexed_commit == C2


@pytest.mark.asyncio
async def test_duplicate_push_deliveries_create_one_job(db_session, session_factory):
    repo = await setup_repo(db_session)
    results = [await tasks.request_push_reindex(str(repo.id), C2, session_factory=session_factory)
               for _ in range(3)]
    assert [r["status"] for r in results] == ["created", "skipped", "skipped"]
    assert await count(session_factory, IndexingJob) == 1


@pytest.mark.asyncio
async def test_push_for_an_already_published_commit_is_skipped(db_session, session_factory):
    repo = await setup_repo(db_session)
    github = FakeGitHub({C1: BASE})
    await index_at(session_factory, db_session, repo, make_pipeline(session_factory, github), github, C1)
    result = await tasks.request_push_reindex(str(repo.id), C1, session_factory=session_factory)
    assert result == {"status": "skipped", "reason": "already_indexed"}


# ------------------------------------------------------------------ graph consistency

@pytest.mark.asyncio
async def test_incremental_graph_matches_a_full_rebuild_after_many_changes(db_session, session_factory):
    v2 = dict(BASE)
    v2["pkg/util.py"] = "def helper():\n    return 7\n\n\ndef extra():\n    return helper()\n"  # symbols change
    v2["pkg/new.py"] = "from pkg.util import extra\n\n\ndef use():\n    return extra()\n"  # added
    v2.pop("web/x.ts")
    v2["web/x2.ts"] = "export const x = 1;\n"  # identical rename
    v2["web/index.ts"] = 'import { x } from "./x2";\nexport { x };\nexport const run = () => x;\n'  # exports change
    v3 = dict(v2)
    v3.pop("pkg/models.py")  # base class deleted
    v3["pkg/main.py"] = "from pkg.util import helper, extra\n\n\ndef main():\n    return helper() + extra()\n"
    github = FakeGitHub({C1: BASE, C2: v2, C3: v3})
    pipeline = make_pipeline(session_factory, github)

    incremental = await setup_repo(db_session)
    for commit in (C1, C2, C3):
        _, job = await index_at(session_factory, db_session, incremental, pipeline, github, commit)
        assert job.status == "succeeded"
        snap = await snapshot(session_factory, incremental.id)
        assert snap["repo"].graph_commit_sha == snap["repo"].last_indexed_commit == commit
        assert snap["chunk_commits"] == {commit} and not snap["dangling"]

    _, installation, _ = await make_user_with_installation(db_session, 79, "fresh", 7779)
    fresh = Repository(installation_id=installation.id, github_repo_id=557, name="f", owner="fresh",
                       full_name="fresh/f")
    db_session.add(fresh)
    await db_session.commit()
    await index_at(session_factory, db_session, fresh, pipeline, github, C3)
    a, b = await snapshot(session_factory, incremental.id), await snapshot(session_factory, fresh.id)
    assert a["files"] == b["files"]
    assert a["edges"] == b["edges"]


@pytest.mark.asyncio
async def test_request_indexing_records_the_target_and_repins_queued_jobs(db_session, session_factory):
    repo = await setup_repo(db_session)
    job, created = await request_indexing(db_session, repo, trigger="push", commit_sha=C1, requested_ref="main")
    assert created
    again, created = await request_indexing(db_session, repo, trigger="push", commit_sha=C2, requested_ref="main")
    assert not created and again.id == job.id and again.commit_sha == C2
    async with session_factory() as s:
        r = await s.get(Repository, repo.id)
        assert (r.target_commit_sha, r.target_ref) == (C2, "main")
    # A manual (unpinned) request does not move a pinned job.
    manual, created = await request_indexing(db_session, repo)
    assert not created and manual.commit_sha == C2


@pytest.mark.asyncio
async def test_superseded_status_is_not_active_and_allows_a_new_job(db_session, session_factory):
    repo = await setup_repo(db_session)
    job, _ = await request_indexing(db_session, repo)
    async with session_factory() as s:
        await s.execute(update(IndexingJob).where(IndexingJob.id == job.id).values(status="superseded"))
        await s.commit()
    _, created = await request_indexing(db_session, repo)
    assert created
    assert settings.INDEX_LEASE_SECONDS > 0 and GitHubNotFoundError
