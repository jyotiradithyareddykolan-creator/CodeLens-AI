"""Hybrid retrieval: ranking logic (pure) and retrieval against an indexed repository."""

import uuid
from types import SimpleNamespace

import pytest

from app.rag.query import analyze_query
from app.rag.retrieval import (
    HybridRetriever,
    RetrievalFilters,
    RetrievedChunk,
    apply_min_score,
    apply_relative_threshold,
    code_terms,
    fuse,
    reciprocal_rank_fusion,
)
from tests.rag_helpers import FILES, FakeEmbedder, hash_embedding, index_repository, make_repo


def fake_hit(name, signal, score, *, content=None, path="a.py", line=1):
    chunk = SimpleNamespace(id=uuid.uuid5(uuid.NAMESPACE_DNS, name), content=content or name,
                            content_hash=(content or name) + "-hash", start_line=line, end_line=line + 1,
                            qualified_name=name, symbol_name=name)
    return RetrievedChunk(chunk=chunk, file_path=path, scores={signal: score})


# ------------------------------------------------------------------ pure ranking

def test_rrf_orders_by_summed_reciprocal_ranks():
    fused = reciprocal_rank_fusion({"vector": ["a", "b", "c"], "keyword": ["c", "a", "d"]}, k=60)
    # a: 1/61 + 1/62; c: 1/63 + 1/61; b: 1/62; d: 1/63
    assert fused["a"] == pytest.approx(1 / 61 + 1 / 62)
    assert fused["c"] == pytest.approx(1 / 63 + 1 / 61)
    assert sorted(fused, key=fused.get, reverse=True) == ["a", "c", "b", "d"]


def test_rrf_counts_duplicates_in_one_list_once():
    fused = reciprocal_rank_fusion({"vector": ["a", "a", "b"]}, k=1)
    assert fused == {"a": pytest.approx(1 / 2), "b": pytest.approx(1 / 3)}


def test_rrf_uses_ranks_not_raw_scores():
    # A huge keyword score must not dominate: only positions matter.
    lists = {
        "vector": [fake_hit("x", "vector", 0.9), fake_hit("y", "vector", 0.8)],
        "keyword": [fake_hit("y", "keyword", 5000.0), fake_hit("x", "keyword", 0.001)],
    }
    out = fuse(lists, k=60, top_k=10)
    assert {h.chunk.qualified_name for h in out} == {"x", "y"}
    assert out[0].fused_score == pytest.approx(out[1].fused_score)
    # Raw per-signal scores are preserved, not combined.
    y = next(h for h in out if h.chunk.qualified_name == "y")
    assert y.scores == {"vector": 0.8, "keyword": 5000.0} and y.ranks == {"vector": 2, "keyword": 1}


def test_fuse_deduplicates_chunks_and_identical_content_and_applies_top_k():
    lists = {
        "vector": [fake_hit("a", "vector", 0.9), fake_hit("copy", "vector", 0.85, content="a", path="b.py"),
                   fake_hit("b", "vector", 0.5), fake_hit("c", "vector", 0.4)],
        "keyword": [fake_hit("a", "keyword", 2.0), fake_hit("a", "keyword", 2.0)],
    }
    out = fuse(lists, k=60, top_k=2)
    names = [h.chunk.qualified_name for h in out]
    assert names[0] == "a" and "copy" not in names and len(names) == 2
    assert out[0].signals == ["vector", "keyword"]


def test_thresholds():
    hits = [fake_hit("a", "vector", 0.62), fake_hit("b", "vector", 0.29)]
    assert [h.chunk.qualified_name for h in apply_min_score(hits, "vector", 0.3)] == ["a"]
    kw = [fake_hit("a", "keyword", 1.0), fake_hit("b", "keyword", 0.2), fake_hit("c", "keyword", 0.1)]
    assert [h.chunk.qualified_name for h in apply_relative_threshold(kw, "keyword", 0.15)] == ["a", "b"]
    assert apply_relative_threshold([], "keyword", 0.5) == []
    assert apply_relative_threshold([fake_hit("z", "keyword", 0.0)], "keyword", 0.5) == []


def test_code_terms_matches_sql_tokenization():
    assert code_terms("getUserName(auth_service.py)") == [
        "getusername", "auth", "service", "py", "get", "user", "name", "auth", "service", "py"]


# ------------------------------------------------------------------ against an indexed repository

async def retrieve(db_session, repo, question, *, vector=True, filters=None, **kwargs):
    analysis = analyze_query(question)
    query_vector = hash_embedding(analysis.retrieval_text) if vector else None
    return await HybridRetriever(**kwargs).retrieve(db_session, repo.id, analysis, query_vector, filters)


@pytest.mark.asyncio
async def test_keyword_search_finds_identifiers(db_session):
    _, repo, _ = await make_repo(db_session)
    await index_repository(db_session, repo)
    analysis = analyze_query("Which functions call create_user?")
    hits = await HybridRetriever().keyword_search(db_session, repo.id, analysis, RetrievalFilters())
    paths = {(h.file_path, h.chunk.symbol_name) for h in hits}
    assert ("app/auth.py", "create_user") in paths  # definition
    assert ("app/api.py", "register") in paths  # call site
    assert all(h.scores["keyword"] > 0 for h in hits)


@pytest.mark.asyncio
async def test_keyword_search_splits_camel_case(db_session):
    _, repo, _ = await make_repo(db_session)
    await index_repository(db_session, repo)
    hits = await HybridRetriever().keyword_search(db_session, repo.id, analyze_query("where is fetchUserProfile?"),
                                                  RetrievalFilters())
    assert hits[0].file_path == "frontend/src/client.ts"


@pytest.mark.asyncio
async def test_vector_search_respects_similarity_threshold(db_session):
    _, repo, _ = await make_repo(db_session)
    await index_repository(db_session, repo)
    result = await retrieve(db_session, repo, "verify JWT token signature", min_vector_similarity=0.99)
    assert result.metadata["after_thresholds"]["vector"] == 0
    assert result.metadata["candidates"]["vector"] > 0
    result = await retrieve(db_session, repo, "verify JWT token signature", min_vector_similarity=0.0)
    assert result.chunks[0].chunk.symbol_name == "verify_token"
    assert "vector" in result.chunks[0].signals


@pytest.mark.asyncio
async def test_hybrid_combines_signals_and_reports_metadata(db_session):
    _, repo, _ = await make_repo(db_session)
    await index_repository(db_session, repo)
    # The hash test embeddings score lower than Gemini's (thresholds are tested separately).
    result = await retrieve(db_session, repo, "How does verify_token check the JWT?", min_vector_similarity=0.2)
    top = result.chunks[0]
    assert top.chunk.symbol_name == "verify_token"
    assert set(top.signals) == {"vector", "keyword", "symbol"}
    meta = result.metadata
    assert meta["vector_status"] == "ok" and meta["returned"] == len(result.chunks)
    assert set(meta["candidates"]) == {"vector", "keyword", "symbol"}
    ids = [h.chunk.id for h in result.chunks]
    assert len(ids) == len(set(ids))


@pytest.mark.asyncio
async def test_file_reference_retrieves_that_file(db_session):
    _, repo, _ = await make_repo(db_session)
    await index_repository(db_session, repo)
    result = await retrieve(db_session, repo, "What is in app/db.py?", vector=False)
    assert result.chunks and all(h.file_path == "app/db.py" for h in result.chunks if "symbol" in h.signals)
    assert any(h.chunk.symbol_name == "get_engine" for h in result.chunks)


@pytest.mark.asyncio
async def test_filters_restrict_path_and_symbol_type(db_session):
    _, repo, _ = await make_repo(db_session)
    await index_repository(db_session, repo)
    result = await retrieve(db_session, repo, "user", min_vector_similarity=0.0,
                            filters=RetrievalFilters(path_prefix="frontend/"))
    assert result.chunks and {h.file_path for h in result.chunks} == {"frontend/src/client.ts"}
    result = await retrieve(db_session, repo, "create_user verify_token register", min_vector_similarity=0.0,
                            filters=RetrievalFilters(symbol_types=["function"]))
    assert result.chunks and {h.chunk.symbol_type for h in result.chunks} == {"function"}


@pytest.mark.asyncio
async def test_retrieval_never_crosses_repositories(db_session):
    _, repo_a, _ = await make_repo(db_session, 1, 10, 100, name="a")
    _, repo_b, _ = await make_repo(db_session, 2, 20, 200, name="b")
    await index_repository(db_session, repo_a)
    await index_repository(db_session, repo_b, files={"lib/other.py": "def verify_token():\n    return 'b'\n"})
    for repo, expected in ((repo_a, set(FILES)), (repo_b, {"lib/other.py"})):
        result = await retrieve(db_session, repo, "verify_token", min_vector_similarity=0.0)
        assert result.chunks
        assert all(h.chunk.repository_id == repo.id and h.file_path in expected for h in result.chunks)


@pytest.mark.asyncio
async def test_empty_results(db_session):
    _, repo, _ = await make_repo(db_session)
    await index_repository(db_session, repo)
    result = await retrieve(db_session, repo, "kubernetes helm chart ingress", vector=False)
    assert result.empty and result.metadata["returned"] == 0
    _, empty_repo, _ = await make_repo(db_session, 3, 30, 300, name="empty")
    assert (await retrieve(db_session, empty_repo, "verify_token")).empty


@pytest.mark.asyncio
async def test_missing_query_vector_falls_back_to_keyword(db_session):
    _, repo, _ = await make_repo(db_session)
    await index_repository(db_session, repo)
    analysis = analyze_query("verify_token")
    result = await HybridRetriever().retrieve(db_session, repo.id, analysis, None, vector_status="unavailable")
    assert result.metadata["vector_status"] == "unavailable"
    assert "vector" not in result.metadata["candidates"]
    assert result.chunks[0].chunk.symbol_name == "verify_token"


@pytest.mark.asyncio
async def test_fake_embedder_records_queries():
    embedder = FakeEmbedder()
    vector = await embedder.embed_query("hello world")
    assert embedder.queries == ["hello world"] and len(vector) > 0
