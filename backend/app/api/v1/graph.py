"""Dependency graph APIs (Phase 6). Sign-in and repository ownership required (404 otherwise).

All reads are bounded and scoped to the owned repository. The graph is built while
indexing; ``rebuild`` queues a full re-index job (it never runs inline).
"""

import logging
import uuid
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.auth import require_current_user
from app.api.v1.indexing import _start as start_indexing_job
from app.api.v1.repositories import get_owned_repository
from app.core.rate_limit import graph_query_rate_limiter, graph_rebuild_rate_limiter
from app.database.session import get_async_db
from app.graph import impact as impact_engine
from app.graph import queries
from app.graph.build import EXTRACTION_VERSION
from app.indexing.parsing.models import SymbolKind
from app.graph.schemas import (
    GraphStatusResponse,
    ImpactRequest,
    ImpactResponse,
    OverviewResponse,
    RelationsResponse,
    SearchResponse,
    SubgraphResponse,
    UnresolvedResponse,
)
from app.indexing import jobs as job_service
from app.models import Repository, User
from app.schemas.indexing import IndexingJobResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/repositories", tags=["Dependency Graph"], dependencies=[Depends(require_current_user)])

PathParam = Query(..., min_length=1, max_length=1024, description="Repository-relative file path")
SymbolParam = Query(None, min_length=1, max_length=512, description="Qualified symbol name (omit for the file)")
_MESSAGES = {
    "none": "No dependency graph yet. Index the repository to build it.",
    "ready": "The dependency graph matches the indexed commit.",
    "needs_rebuild": "The graph was built by an older version or from a partial parse. Rebuild it for "
                     "call and inheritance relationships.",
    "building": "The dependency graph is being built.",
    "stale": "The dependency graph is older than the indexed commit.",
}


async def _limit(limiter, user: User, message: str) -> None:
    result = await limiter.hit(str(user.id))
    if not result.allowed:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=message,
                            headers={"Retry-After": str(result.retry_after)})


async def _repo(db: AsyncSession, user: User, repo_id: uuid.UUID) -> Repository:
    repo = await get_owned_repository(db, user, repo_id)
    await _limit(graph_query_rate_limiter, user, "Too many graph requests. Please wait a moment.")
    await queries.begin_snapshot_read(db)
    # Re-read inside the snapshot so the graph status matches the rows read next.
    await db.refresh(repo)
    return repo


async def _locate(db: AsyncSession, repo: Repository, path: str, qualified_name: Optional[str]) -> queries.Located:
    try:
        return await queries.locate(db, repo.id, path, qualified_name)
    except queries.GraphNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from None


@router.get("/{repo_id}/graph/status", response_model=GraphStatusResponse, summary="Dependency graph status")
async def graph_status(repo_id: uuid.UUID, db: AsyncSession = Depends(get_async_db),
                       current_user: User = Depends(require_current_user)):
    repo = await get_owned_repository(db, current_user, repo_id)
    job = await job_service.active_job(db, repo.id)
    state = queries.status_of(repo)
    if job is not None and state != "ready":
        state = "building"
    return GraphStatusResponse(
        repository_id=str(repo.id), status=state, stored_status=repo.graph_status or "none",
        is_current=state == "ready", graph_commit_sha=repo.graph_commit_sha,
        last_indexed_commit=repo.last_indexed_commit, graph_version=repo.graph_version,
        current_version=EXTRACTION_VERSION, built_at=repo.graph_built_at, stats=repo.graph_stats,
        active_job=({"id": str(job.id), "status": job.status, "trigger": job.trigger, "progress": job.progress}
                    if job is not None else None),
        message=_MESSAGES.get(state, ""))


@router.post("/{repo_id}/graph/rebuild", response_model=IndexingJobResponse, status_code=status.HTTP_202_ACCEPTED,
             summary="Rebuild the dependency graph (queues a full re-index; returns the active job if any)")
async def rebuild_graph(repo_id: uuid.UUID, response: Response, db: AsyncSession = Depends(get_async_db),
                        current_user: User = Depends(require_current_user)):
    await get_owned_repository(db, current_user, repo_id)
    await _limit(graph_rebuild_rate_limiter, current_user, "Too many rebuild requests. Please wait a moment.")
    return await start_indexing_job(db, current_user, repo_id, response, True, "graph")


@router.get("/{repo_id}/graph/overview", response_model=OverviewResponse,
            summary="Module or file overview (most connected first)")
async def graph_overview(repo_id: uuid.UUID, level: Literal["module", "file"] = "module",
                         limit: int = Query(60, ge=1, le=300), db: AsyncSession = Depends(get_async_db),
                         current_user: User = Depends(require_current_user)):
    repo = await _repo(db, current_user, repo_id)
    return await queries.overview(db, repo, level, limit)


SEARCH_KINDS = frozenset({"file", SymbolKind.FUNCTION, SymbolKind.METHOD, SymbolKind.CLASS, SymbolKind.INTERFACE,
                          SymbolKind.TYPE_ALIAS, SymbolKind.ENUM, SymbolKind.NAMESPACE})


@router.get("/{repo_id}/graph/search", response_model=SearchResponse, summary="Find files and symbols")
async def graph_search(repo_id: uuid.UUID, q: str = Query(..., min_length=1, max_length=200),
                       kind: Optional[str] = Query(None, max_length=20), offset: int = Query(0, ge=0, le=10000),
                       limit: int = Query(20, ge=1, le=100), db: AsyncSession = Depends(get_async_db),
                       current_user: User = Depends(require_current_user)):
    if kind is not None and kind not in SEARCH_KINDS:
        # An unknown kind used to return an empty list, hiding the client's mistake.
        raise HTTPException(status_code=422, detail=f"Unknown kind; use one of: {', '.join(sorted(SEARCH_KINDS))}")
    repo = await _repo(db, current_user, repo_id)
    return await queries.search(db, repo, q.strip(), kind, offset, limit)


@router.get("/{repo_id}/graph/neighborhood", response_model=SubgraphResponse,
            summary="Bounded neighbourhood of a file or symbol")
async def graph_neighborhood(
    repo_id: uuid.UUID,
    path: str = PathParam,
    qualified_name: Optional[str] = SymbolParam,
    direction: Literal["up", "down", "both"] = "both",
    depth: int = Query(1, ge=1, le=3),
    types: Optional[List[str]] = Query(None, max_length=8),
    include_possible: bool = False,
    limit: int = Query(queries.MAX_NEIGHBORHOOD_NODES, ge=1, le=300),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    repo = await _repo(db, current_user, repo_id)
    center = await _locate(db, repo, path, qualified_name)
    wanted = set(types) if types else set(queries.ALL_TYPES)
    if not wanted <= set(queries.ALL_TYPES):
        raise HTTPException(status_code=422, detail="Unknown relationship type")
    return await queries.neighborhood(db, repo, center, direction, depth, wanted, include_possible, limit)


@router.get("/{repo_id}/graph/callers", response_model=RelationsResponse, summary="Who calls a symbol")
async def graph_callers(repo_id: uuid.UUID, path: str = PathParam, qualified_name: str = Query(
                            ..., min_length=1, max_length=512), include_possible: bool = True,
                        offset: int = Query(0, ge=0, le=10000), limit: int = Query(50, ge=1, le=200),
                        db: AsyncSession = Depends(get_async_db), current_user: User = Depends(require_current_user)):
    repo = await _repo(db, current_user, repo_id)
    target = await _locate(db, repo, path, qualified_name)
    return await queries.callers(db, repo, target, include_possible, offset, limit)


@router.get("/{repo_id}/graph/callees", response_model=RelationsResponse,
            summary="What a symbol (or a file's module-level code) calls")
async def graph_callees(repo_id: uuid.UUID, path: str = PathParam, qualified_name: Optional[str] = SymbolParam,
                        offset: int = Query(0, ge=0, le=10000), limit: int = Query(50, ge=1, le=200),
                        db: AsyncSession = Depends(get_async_db), current_user: User = Depends(require_current_user)):
    repo = await _repo(db, current_user, repo_id)
    source = await _locate(db, repo, path, qualified_name)
    return await queries.callees(db, repo, source, offset, limit)


@router.get("/{repo_id}/graph/dependents", response_model=RelationsResponse,
            summary="Files that depend on a file (direct and indirect)")
async def graph_dependents(repo_id: uuid.UUID, path: str = PathParam, depth: int = Query(1, ge=1, le=6),
                           offset: int = Query(0, ge=0, le=10000), limit: int = Query(50, ge=1, le=200),
                           db: AsyncSession = Depends(get_async_db),
                           current_user: User = Depends(require_current_user)):
    repo = await _repo(db, current_user, repo_id)
    target = await _locate(db, repo, path, None)
    return await queries.dependents(db, repo, target, depth, offset, limit)


@router.post("/{repo_id}/graph/impact", response_model=ImpactResponse,
             summary="What may be affected if these files / symbols change")
async def graph_impact(repo_id: uuid.UUID, payload: ImpactRequest, db: AsyncSession = Depends(get_async_db),
                       current_user: User = Depends(require_current_user)):
    repo = await _repo(db, current_user, repo_id)
    try:
        return await impact_engine.analyze_impact(db, repo, payload)
    except queries.GraphNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from None


@router.get("/{repo_id}/graph/unresolved", response_model=UnresolvedResponse,
            summary="Call / inheritance sites the resolver could not confirm")
async def graph_unresolved(
    repo_id: uuid.UUID,
    path: Optional[str] = Query(None, min_length=1, max_length=1024),
    resolution: Optional[List[Literal["unresolved", "external", "dynamic", "ambiguous", "inferred"]]] = Query(None),
    offset: int = Query(0, ge=0, le=100000),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    repo = await _repo(db, current_user, repo_id)
    file = await _locate(db, repo, path, None) if path else None
    states = resolution or ["unresolved", "dynamic", "ambiguous"]
    return await queries.unresolved(db, repo, file, states, offset, limit)
