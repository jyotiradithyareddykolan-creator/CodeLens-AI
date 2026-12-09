"""Live PostgreSQL + pgvector tests for Phase 4 retrieval and chat (opt-in).

Skipped unless CODELENS_TEST_POSTGRES_URL points at a *disposable* database (the
schema is rebuilt with Alembic and dropped afterwards). Gemini is mocked.
"""

import random
import re

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.v1.chat import get_chat_service
from app.core.config import settings
from app.core.rate_limit import chat_rate_limiter
from app.database.session import get_async_db
from app.main import app
from app.rag.chat import ChatService
from app.rag.generation import GeminiAnswerGenerator
from app.rag.query import analyze_query
from app.rag.retrieval import HybridRetriever, RetrievalFilters
from tests.rag_helpers import FILES, FakeEmbedder, GeminiStub, gemini_response, hash_embedding, index_repository, make_repo
from tests.test_postgres_integration import POSTGRES_URL, async_url, migrated_postgres  # noqa: F401

pytestmark = pytest.mark.skipif(
    not POSTGRES_URL, reason="CODELENS_TEST_POSTGRES_URL not set (live PostgreSQL tests)"
)


@pytest_asyncio.fixture
async def pg_factory(migrated_postgres):  # noqa: F811
    engine = create_async_engine(async_url(POSTGRES_URL))
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:  # clean slate between tests (schema stays)
        await conn.execute(text("TRUNCATE users, repositories, github_installations RESTART IDENTITY CASCADE"))
    yield factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_search_vector_is_generated_with_code_aware_terms(pg_factory):
    async with pg_factory() as session:
        _, repo, _ = await make_repo(session)
        await index_repository(session, repo)
        row = (await session.execute(text(
            "SELECT search_vector::text FROM code_chunks WHERE symbol_name = 'fetchUserProfile'"))).scalar_one()
        for term in ("'fetchuserprofile'", "'fetch'", "'user'", "'profile'", "'userid'"):
            assert term in row
        # A-weight for the symbol name.
        assert re.search(r"'fetchuserprofile':[0-9,A-C]*\d+A", row)
        nulls = (await session.execute(text("SELECT count(*) FROM code_chunks WHERE search_vector IS NULL"))).scalar()
        assert nulls == 0


@pytest.mark.asyncio
async def test_gin_index_is_usable(pg_factory):
    async with pg_factory() as session:
        await session.execute(text("SET LOCAL enable_seqscan = off"))
        plan = "\n".join(r[0] for r in (await session.execute(text(
            "EXPLAIN SELECT id FROM code_chunks WHERE search_vector @@ to_tsquery('simple', 'verify <-> token')"
        ))).all())
    assert "ix_code_chunks_search_vector" in plan


@pytest.mark.asyncio
async def test_postgres_keyword_vector_and_hybrid_retrieval(pg_factory):
    async with pg_factory() as session:
        _, repo, _ = await make_repo(session)
        await index_repository(session, repo)
        # Hash test embeddings score lower than Gemini's; the default threshold is calibrated
        # for gemini-embedding-2, so this test sets one that suits the fake vectors.
        retriever = HybridRetriever(min_vector_similarity=0.2)

        calls = await retriever.keyword_search(session, repo.id, analyze_query("Which functions call create_user?"),
                                               RetrievalFilters())
        found = {(h.file_path, h.chunk.symbol_name) for h in calls}
        assert {("app/auth.py", "create_user"), ("app/api.py", "register")} <= found
        assert all(h.scores["keyword"] > 0 for h in calls)

        camel = await retriever.keyword_search(session, repo.id, analyze_query("user profile fetch"),
                                               RetrievalFilters())
        assert camel[0].file_path == "frontend/src/client.ts"

        stemmed = await retriever.keyword_search(session, repo.id, analyze_query("verification of tokens"),
                                                 RetrievalFilters())
        assert any(h.chunk.symbol_name == "verify_token" for h in stemmed)

        analysis = analyze_query("How does verify_token check the JWT?")
        result = await retriever.retrieve(session, repo.id, analysis, hash_embedding(analysis.retrieval_text))
        top = result.chunks[0]
        assert top.chunk.symbol_name == "verify_token" and set(top.signals) == {"vector", "keyword", "symbol"}
        assert 0 < top.scores["vector"] <= 1.0
        assert result.metadata["vector_status"] == "ok"

        filtered = await retriever.retrieve(session, repo.id, analyze_query("user"), hash_embedding("user"),
                                            RetrievalFilters(path_prefix="frontend/"))
        assert filtered.chunks and {h.file_path for h in filtered.chunks} == {"frontend/src/client.ts"}


@pytest.mark.asyncio
async def test_postgres_retrieval_is_repository_scoped(pg_factory):
    async with pg_factory() as session:
        _, repo_a, _ = await make_repo(session, 1, 10, 100, name="a")
        _, repo_b, _ = await make_repo(session, 2, 20, 200, name="b")
        await index_repository(session, repo_a)
        await index_repository(session, repo_b, files={"lib/other.py": "def verify_token():\n    return 'b'\n"})
        analysis = analyze_query("verify_token")
        for repo, allowed in ((repo_a, set(FILES)), (repo_b, {"lib/other.py"})):
            result = await HybridRetriever(min_vector_similarity=0.0).retrieve(
                session, repo.id, analysis, hash_embedding("verify_token"))
            assert result.chunks
            assert {h.file_path for h in result.chunks} <= allowed
            assert {h.chunk.repository_id for h in result.chunks} == {repo.id}


@pytest.mark.asyncio
async def test_reindexing_updates_keyword_search(pg_factory):
    async with pg_factory() as session:
        _, repo, _ = await make_repo(session)
        await index_repository(session, repo)
        changed = dict(FILES)
        changed["app/auth.py"] = "def rotate_signing_keys():\n    return []\n"
        await index_repository(session, repo, files=changed, commit="e" * 40)
        retriever = HybridRetriever()
        new = await retriever.keyword_search(session, repo.id, analyze_query("rotate_signing_keys"), RetrievalFilters())
        assert new and new[0].chunk.commit_sha == "e" * 40
        old = await retriever.symbol_search(session, repo.id, analyze_query("verify_token"), RetrievalFilters())
        assert old == []  # the removed function is gone from the index


@pytest.mark.asyncio
async def test_chat_workflow_on_postgres(pg_factory, client, monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key-0123456789")
    chat_rate_limiter.reset()
    async with pg_factory() as session:
        _, repo, headers = await make_repo(session)
        await index_repository(session, repo)

    async def pg_db():
        async with pg_factory() as session:
            yield session

    stub = GeminiStub(gemini_response({
        "answer": "`verify_token` decodes the JWT [S1].", "citations": [{"source_id": "S1"}],
        "evidence": "sufficient"}))

    async def no_sleep(_):
        return None

    previous = app.dependency_overrides.get(get_async_db)
    app.dependency_overrides[get_async_db] = pg_db
    app.dependency_overrides[get_chat_service] = lambda: ChatService(
        embedder_factory=FakeEmbedder,
        generator_factory=lambda: GeminiAnswerGenerator(api_key="k", transport=stub.transport(), sleep=no_sleep))
    try:
        conv = (await client.post(f"/api/v1/repositories/{repo.id}/conversations", headers=headers)).json()
        response = await client.post(f"/api/v1/conversations/{conv['id']}/messages",
                                     json={"content": "How does verify_token check the JWT?"}, headers=headers)
        assert response.status_code == 201, response.text
        answer = response.json()["assistant_message"]
        citation = answer["citations"][0]
        assert citation["file_path"] == "app/auth.py" and citation["symbol"] == "verify_token"
        assert answer["retrieval"]["retrieval"]["candidates"]["keyword"] > 0

        source = (await client.get(f"/api/v1/repositories/{repo.id}/index/source",
                                   params={"path": citation["file_path"]}, headers=headers)).json()
        lines = source["content"].split("\n")
        cited = "\n".join(lines[citation["start_line"] - 1:citation["end_line"]])
        assert cited == citation["snippet"]

        detail = (await client.get(f"/api/v1/conversations/{conv['id']}", headers=headers)).json()
        assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
        assert (await client.delete(f"/api/v1/conversations/{conv['id']}", headers=headers)).status_code == 204
        async with pg_factory() as session:
            left = (await session.execute(text("SELECT count(*) FROM messages"))).scalar()
        assert left == 0
    finally:
        app.dependency_overrides[get_async_db] = previous
        app.dependency_overrides.pop(get_chat_service, None)
        chat_rate_limiter.reset()


def _vector_literal(values) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in values) + "]"


@pytest.mark.asyncio
async def test_vector_search_keeps_results_when_hnsw_candidates_belong_to_other_repos(pg_factory):
    """HNSW returns ~ef_search (40) nearest rows across *all* repositories before the
    repository filter is applied. Without iterative index scans, a repository whose
    chunks are not among those 40 would get no vector results at all."""
    from app.indexing.store import search_similar_chunks

    query = hash_embedding("where is the request handled")
    async with pg_factory() as session:
        _, crowd, _ = await make_repo(session, github_id=1, installation_id=10, repo_id=100, name="crowd")
        _, target, _ = await make_repo(session, github_id=2, installation_id=20, repo_id=200, name="target")
        await index_repository(session, crowd, files={
            f"pkg/m{i}.py": f"def func_{i}(x):\n    return x + {i}\n" for i in range(80)})
        await index_repository(session, target, files={
            "app/one.py": "def one():\n    return 1\n", "app/two.py": "def two():\n    return 2\n"})
        # Crowd chunks sit close to the query (distinct vectors); target chunks are unrelated.
        rng = random.Random(7)
        for repo, near in ((crowd, True), (target, False)):
            ids = (await session.execute(text("SELECT id FROM chunk_embeddings WHERE repository_id = :r"),
                                         {"r": repo.id})).scalars().all()
            for row_id in ids:
                if near:
                    vec = [x + rng.gauss(0, 0.01) for x in query]
                else:
                    vec = [rng.gauss(0, 1) for _ in query]
                await session.execute(text("UPDATE chunk_embeddings SET embedding = CAST(:v AS vector) WHERE id = :i"),
                                      {"v": _vector_literal(vec), "i": row_id})
        await session.commit()
        crowd_rows = (await session.execute(text(
            "SELECT count(*) FROM chunk_embeddings WHERE repository_id = :r"), {"r": crowd.id})).scalar()
        assert crowd_rows > 40

        # Force the HNSW index path, as the planner chooses on large tables.
        await session.execute(text("SET LOCAL enable_seqscan = off"))
        await session.execute(text("SET LOCAL enable_sort = off"))
        await session.execute(text("SET LOCAL enable_bitmapscan = off"))
        await session.execute(text("SET LOCAL enable_indexscan = on"))
        hits = await search_similar_chunks(session, target.id, query, 5)
        target_chunks = (await session.execute(text(
            "SELECT count(*) FROM code_chunks WHERE repository_id = :r"), {"r": target.id})).scalar()
    assert {h.file_path for h in hits} == {"app/one.py", "app/two.py"}
    assert len(hits) == min(5, target_chunks)
