"""Hybrid code retrieval: vector + keyword + exact symbol/path signals fused with RRF.

Signals
-------
* **vector**: pgvector cosine similarity between the question embedding and chunk
  embeddings (existing Phase 3 HNSW index). Hits below
  ``RAG_MIN_VECTOR_SIMILARITY`` are discarded.
* **keyword**: PostgreSQL full-text search over ``code_chunks.search_vector``
  (``simple`` configuration, identifiers indexed whole and split, see migration 005),
  ranked by ``ts_rank_cd``. Hits scoring below ``RAG_KEYWORD_RELATIVE_THRESHOLD`` of
  the best keyword hit are discarded (relative, because ``ts_rank_cd`` values are not
  comparable across queries). Other dialects use an equivalent in-Python scorer.
* **symbol**: exact symbol-name matches for identifiers in the question and chunks of
  files the question names.

Fusion
------
Reciprocal Rank Fusion: ``score(d) = sum over signals of 1 / (k + rank_signal(d))``.
Only ranks are combined; cosine similarities and ``ts_rank_cd`` values live on
different scales and are kept (per signal) for transparency, never added together.

Every query is restricted to one repository id, so chunks of other repositories can
never be returned. The caller is responsible for checking that the user owns it.
"""

import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Dict, Hashable, Iterable, List, Optional, Sequence

from sqlalchemy import bindparam, func, literal_column, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.indexing.store import _dialect, chunk_filter_clauses, escape_like, search_similar_chunks
from app.models import CodeChunk, IndexedFile
from app.rag.query import QueryAnalysis, split_identifier, stem

logger = logging.getLogger(__name__)

SIGNALS = ("vector", "keyword", "symbol")
MAX_CHUNKS_PER_FILE_REFERENCE = 6


@dataclass
class RetrievalFilters:
    path_prefix: Optional[str] = None
    symbol_types: Optional[List[str]] = None


@dataclass
class RetrievedChunk:
    chunk: CodeChunk
    file_path: str
    scores: Dict[str, float] = field(default_factory=dict)  # per-signal raw score
    ranks: Dict[str, int] = field(default_factory=dict)  # per-signal 1-based rank
    fused_score: float = 0.0

    @property
    def chunk_id(self) -> uuid.UUID:
        return self.chunk.id

    @property
    def signals(self) -> List[str]:
        return [s for s in SIGNALS if s in self.ranks]


@dataclass
class RetrievalResult:
    chunks: List[RetrievedChunk]
    metadata: Dict[str, object]

    @property
    def empty(self) -> bool:
        return not self.chunks


# ------------------------------------------------------------------ pure ranking logic

def reciprocal_rank_fusion(ranked_lists: Dict[str, Sequence[Hashable]], k: int = 60) -> Dict[Hashable, float]:
    """Fuse ranked id lists. Duplicates within one list count once (best rank)."""
    fused: Dict[Hashable, float] = {}
    for items in ranked_lists.values():
        seen = set()
        rank = 0
        for item in items:
            if item in seen:
                continue
            seen.add(item)
            rank += 1
            fused[item] = fused.get(item, 0.0) + 1.0 / (k + rank)
    return fused


def apply_min_score(hits: Sequence[RetrievedChunk], signal: str, minimum: float) -> List[RetrievedChunk]:
    return [h for h in hits if h.scores.get(signal, 0.0) >= minimum]


def apply_relative_threshold(hits: Sequence[RetrievedChunk], signal: str, fraction: float) -> List[RetrievedChunk]:
    if not hits:
        return []
    best = max(h.scores.get(signal, 0.0) for h in hits)
    if best <= 0:
        return []
    return [h for h in hits if h.scores.get(signal, 0.0) >= best * fraction]


def fuse(signal_hits: Dict[str, Sequence[RetrievedChunk]], k: int, top_k: int) -> List[RetrievedChunk]:
    """Merge per-signal hit lists (each ordered best-first) into one deduplicated list.

    Chunks are identified by id (one location each); chunks with identical content at
    different locations (copied code) keep only the best-ranked copy.
    """
    merged: Dict[uuid.UUID, RetrievedChunk] = {}
    ranked: Dict[str, List[uuid.UUID]] = {}
    for signal, hits in signal_hits.items():
        ids: List[uuid.UUID] = []
        for hit in hits:
            if hit.chunk.id in ids:
                continue
            ids.append(hit.chunk.id)
            entry = merged.setdefault(hit.chunk.id, RetrievedChunk(chunk=hit.chunk, file_path=hit.file_path))
            entry.ranks[signal] = len(ids)
            if signal in hit.scores:
                entry.scores[signal] = hit.scores[signal]
        ranked[signal] = ids
    fused = reciprocal_rank_fusion(ranked, k)
    for chunk_id, score in fused.items():
        merged[chunk_id].fused_score = score
    ordered = sorted(merged.values(), key=lambda h: (-h.fused_score, h.file_path, h.chunk.start_line))
    out: List[RetrievedChunk] = []
    seen_content = set()
    for hit in ordered:
        content_key = hit.chunk.content_hash or hit.chunk.content
        if content_key in seen_content:
            continue
        seen_content.add(content_key)
        out.append(hit)
        if len(out) >= top_k:
            break
    return out


# ------------------------------------------------------------------ keyword scoring (non-PostgreSQL)

_NON_ALNUM = re.compile(r"[^A-Za-z0-9]+")
_CAMEL_SPLIT = re.compile(r"([A-Z]+)([A-Z][a-z])|([a-z0-9])([A-Z])")


def code_terms(text: Optional[str]) -> List[str]:
    """Python equivalent of the SQL ``codelens_code_terms`` + ``simple`` tokenizer."""
    words = _NON_ALNUM.sub(" ", text or "")
    split = _CAMEL_SPLIT.sub(lambda m: f"{m.group(1)} {m.group(2)}" if m.group(1) else f"{m.group(3)} {m.group(4)}",
                             words)
    split = _CAMEL_SPLIT.sub(lambda m: f"{m.group(1)} {m.group(2)}" if m.group(1) else f"{m.group(3)} {m.group(4)}",
                             split)
    return (words + " " + split).lower().split()


_WEIGHTS = {"A": 1.0, "B": 0.4, "C": 0.2}  # PostgreSQL ts_rank defaults for A/B/C


def python_keyword_score(chunk: CodeChunk, analysis: QueryAnalysis) -> float:
    fields = {
        "A": code_terms(" ".join(filter(None, [chunk.symbol_name, chunk.qualified_name, chunk.parent_symbol]))),
        "B": code_terms(chunk.context),
        "C": code_terms(chunk.content),
    }
    score = 0.0
    for ident in analysis.identifiers:
        pieces = split_identifier(ident.split(".")[-1])
        whole = re.sub(r"[^a-z0-9]", "", ident.split(".")[-1].lower())
        for weight, terms in fields.items():
            joined = " " + " ".join(terms) + " "
            if pieces and (" " + " ".join(pieces) + " ") in joined or (whole and f" {whole} " in joined):
                score += _WEIGHTS[weight]
    for word in analysis.keywords:
        root = stem(word.lower())
        for weight, terms in fields.items():
            hits = sum(1 for t in terms if t.startswith(root)) if len(root) >= 4 else terms.count(word.lower())
            if hits:
                score += _WEIGHTS[weight] * min(hits, 5) / 5
    return score


# ------------------------------------------------------------------ retriever

class HybridRetriever:
    def __init__(self, *, vector_candidates: Optional[int] = None, keyword_candidates: Optional[int] = None,
                 symbol_candidates: Optional[int] = None, top_k: Optional[int] = None,
                 rrf_k: Optional[int] = None, min_vector_similarity: Optional[float] = None,
                 keyword_relative_threshold: Optional[float] = None):
        self.vector_candidates = vector_candidates or settings.RAG_VECTOR_CANDIDATES
        self.keyword_candidates = keyword_candidates or settings.RAG_KEYWORD_CANDIDATES
        self.symbol_candidates = symbol_candidates or settings.RAG_SYMBOL_CANDIDATES
        self.top_k = top_k or settings.RAG_TOP_K
        self.rrf_k = rrf_k or settings.RAG_RRF_K
        self.min_vector_similarity = (settings.RAG_MIN_VECTOR_SIMILARITY if min_vector_similarity is None
                                      else min_vector_similarity)
        self.keyword_relative_threshold = (settings.RAG_KEYWORD_RELATIVE_THRESHOLD
                                           if keyword_relative_threshold is None else keyword_relative_threshold)

    async def vector_search(self, session: AsyncSession, repository_id: uuid.UUID, query_vector: Sequence[float],
                            filters: RetrievalFilters) -> List[RetrievedChunk]:
        hits = await search_similar_chunks(session, repository_id, query_vector, self.vector_candidates,
                                           path_prefix=filters.path_prefix, symbol_types=filters.symbol_types)
        return [RetrievedChunk(chunk=h.chunk, file_path=h.file_path, scores={"vector": float(h.score)}) for h in hits]

    async def keyword_search(self, session: AsyncSession, repository_id: uuid.UUID, analysis: QueryAnalysis,
                             filters: RetrievalFilters) -> List[RetrievedChunk]:
        tsquery = analysis.tsquery()
        if not tsquery:
            return []
        clauses = chunk_filter_clauses(filters.path_prefix, filters.symbol_types)
        if _dialect(session) == "postgresql":
            vector = literal_column("code_chunks.search_vector")
            query = func.to_tsquery(literal_column("'simple'::regconfig"), bindparam("tsq", tsquery))
            rank = func.ts_rank_cd(vector, query).label("rank")
            rows = (await session.execute(
                select(CodeChunk, IndexedFile.file_path, rank)
                .join(IndexedFile, IndexedFile.id == CodeChunk.file_id)
                .where(CodeChunk.repository_id == repository_id, vector.op("@@")(query), *clauses)
                .order_by(rank.desc(), CodeChunk.id)
                .limit(self.keyword_candidates)
            )).all()
            return [RetrievedChunk(chunk=c, file_path=p, scores={"keyword": float(r)}) for c, p, r in rows]

        rows = (await session.execute(
            select(CodeChunk, IndexedFile.file_path)
            .join(IndexedFile, IndexedFile.id == CodeChunk.file_id)
            .where(CodeChunk.repository_id == repository_id, *clauses)
        )).all()
        hits = [RetrievedChunk(chunk=c, file_path=p, scores={"keyword": python_keyword_score(c, analysis)})
                for c, p in rows]
        hits = [h for h in hits if h.scores["keyword"] > 0]
        hits.sort(key=lambda h: (-h.scores["keyword"], str(h.chunk.id)))
        return hits[: self.keyword_candidates]

    async def symbol_search(self, session: AsyncSession, repository_id: uuid.UUID, analysis: QueryAnalysis,
                            filters: RetrievalFilters) -> List[RetrievedChunk]:
        clauses = chunk_filter_clauses(filters.path_prefix, filters.symbol_types)
        hits: List[RetrievedChunk] = []
        names = [n.lower() for n in analysis.symbol_names()]
        if names:
            rows = (await session.execute(
                select(CodeChunk, IndexedFile.file_path)
                .join(IndexedFile, IndexedFile.id == CodeChunk.file_id)
                .where(CodeChunk.repository_id == repository_id,
                       or_(func.lower(CodeChunk.symbol_name).in_(names),
                           func.lower(CodeChunk.qualified_name).in_([i.lower() for i in analysis.identifiers])),
                       *clauses)
                .order_by(IndexedFile.file_path, CodeChunk.start_byte)
                .limit(self.symbol_candidates)
            )).all()
            hits += [RetrievedChunk(chunk=c, file_path=p, scores={"symbol": 1.0}) for c, p in rows]
        for ref in analysis.file_references[:5]:
            ref = ref.strip("/")
            rows = (await session.execute(
                select(CodeChunk, IndexedFile.file_path)
                .join(IndexedFile, IndexedFile.id == CodeChunk.file_id)
                .where(CodeChunk.repository_id == repository_id,
                       or_(IndexedFile.file_path == ref,
                           IndexedFile.file_path.like(f"%/{escape_like(ref)}", escape="\\")),
                       *clauses)
                .order_by(IndexedFile.file_path, CodeChunk.start_byte)
                .limit(MAX_CHUNKS_PER_FILE_REFERENCE)
            )).all()
            hits += [RetrievedChunk(chunk=c, file_path=p, scores={"symbol": 0.5}) for c, p in rows]
        return hits[: self.symbol_candidates]

    async def retrieve(self, session: AsyncSession, repository_id: uuid.UUID, analysis: QueryAnalysis,
                       query_vector: Optional[Sequence[float]] = None,
                       filters: Optional[RetrievalFilters] = None,
                       vector_status: Optional[str] = None) -> RetrievalResult:
        filters = filters or RetrievalFilters()
        signal_hits: Dict[str, List[RetrievedChunk]] = {}
        raw_counts: Dict[str, int] = {}

        if query_vector is not None:
            vector_hits = await self.vector_search(session, repository_id, query_vector, filters)
            raw_counts["vector"] = len(vector_hits)
            signal_hits["vector"] = apply_min_score(vector_hits, "vector", self.min_vector_similarity)
            vector_status = vector_status or "ok"
        else:
            vector_status = vector_status or "skipped"

        keyword_hits = await self.keyword_search(session, repository_id, analysis, filters)
        raw_counts["keyword"] = len(keyword_hits)
        signal_hits["keyword"] = apply_relative_threshold(keyword_hits, "keyword", self.keyword_relative_threshold)

        symbol_hits = await self.symbol_search(session, repository_id, analysis, filters)
        raw_counts["symbol"] = len(symbol_hits)
        signal_hits["symbol"] = symbol_hits

        chunks = fuse(signal_hits, self.rrf_k, self.top_k)
        best_vector = max((h.scores["vector"] for h in signal_hits.get("vector", [])), default=None)
        metadata: Dict[str, object] = {
            "vector_status": vector_status,
            "candidates": raw_counts,
            "after_thresholds": {s: len(h) for s, h in signal_hits.items()},
            "returned": len(chunks),
            "best_vector_similarity": round(best_vector, 4) if best_vector is not None else None,
            "min_vector_similarity": self.min_vector_similarity,
            "keyword_relative_threshold": self.keyword_relative_threshold,
            "rrf_k": self.rrf_k,
            "top_k": self.top_k,
            "filters": {"path_prefix": filters.path_prefix, "symbol_types": filters.symbol_types},
        }
        logger.info("Hybrid retrieval repo=%s vector=%s candidates=%s returned=%d",
                    repository_id, vector_status, raw_counts, len(chunks))
        return RetrievalResult(chunks=chunks, metadata=metadata)


def summarize_hits(hits: Iterable[RetrievedChunk]) -> List[Dict[str, object]]:
    """Per-chunk retrieval metadata (no code) for persistence and the API."""
    return [
        {
            "chunk_id": str(h.chunk.id),
            "file_path": h.file_path,
            "start_line": h.chunk.start_line,
            "end_line": h.chunk.end_line,
            "symbol": h.chunk.qualified_name or h.chunk.symbol_name,
            "fused_score": round(h.fused_score, 5),
            "scores": {k: round(v, 4) for k, v in h.scores.items()},
            "ranks": dict(h.ranks),
        }
        for h in hits
    ]
