"""Pull Request Analyzer API (Phase 5).

Every route requires a signed-in user and resolves the object through
repository -> installation -> user; anything else is a 404. Nothing here writes to
GitHub: synchronisation and manual analysis only read pull request data.
"""

import logging
import uuid
from collections import defaultdict
from typing import Dict, Iterable, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.auth import require_current_user
from app.api.v1.repositories import get_owned_repository
from app.core.rate_limit import pr_analysis_rate_limiter, pr_sync_rate_limiter
from app.database.session import get_async_db
from app.models import (
    Finding,
    GitHubInstallation,
    ImpactRelationship,
    PRAnalysis,
    PRAnalysisFile,
    PullRequest,
    Repository,
    User,
)
from app.pr_analysis import lifecycle
from app.schemas.pull_request import (
    AnalysisFileHunksResponse,
    AnalysisFileResponse,
    AnalysisRequest,
    AnalysisRequestResponse,
    AnalysisResponse,
    AnalysisSummary,
    FindingCounts,
    FindingSchema,
    HistoryItem,
    HistoryResponse,
    ImpactResponse,
    PullRequestDetailResponse,
    PullRequestListResponse,
    PullRequestResponse,
    SyncResponse,
)
from app.services.github_service import GitHubRateLimitError, GitHubServiceError, github_service

logger = logging.getLogger(__name__)

repository_router = APIRouter(prefix="/repositories", tags=["Pull Requests"],
                              dependencies=[Depends(require_current_user)])
pull_request_router = APIRouter(prefix="/pull-requests", tags=["Pull Requests"],
                                dependencies=[Depends(require_current_user)])
analysis_router = APIRouter(prefix="/pr-analyses", tags=["Pull Requests"],
                            dependencies=[Depends(require_current_user)])

PR_STATES = ("open", "closed", "merged", "all")
ANALYSIS_STATUSES = ("pending", "running", "completed", "failed", "cancelled", "superseded")
CATEGORIES = ("bug", "security", "performance", "breaking_change", "regression", "missing_test")
SEVERITIES = ("critical", "high", "medium", "low", "info")
KINDS = ("confirmed_issue", "potential_risk")


# ------------------------------------------------------------------ ownership

async def get_owned_pull_request(db: AsyncSession, user: User, pr_id: uuid.UUID) -> PullRequest:
    pr = (await db.execute(
        select(PullRequest)
        .join(Repository, Repository.id == PullRequest.repository_id)
        .join(GitHubInstallation, GitHubInstallation.id == Repository.installation_id)
        .where(PullRequest.id == pr_id, GitHubInstallation.user_id == user.id)
    )).scalar_one_or_none()
    if pr is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pull request not found")
    return pr


async def get_owned_analysis(db: AsyncSession, user: User, analysis_id: uuid.UUID) -> PRAnalysis:
    analysis = (await db.execute(
        select(PRAnalysis)
        .join(PullRequest, PullRequest.id == PRAnalysis.pull_request_id)
        .join(Repository, Repository.id == PullRequest.repository_id)
        .join(GitHubInstallation, GitHubInstallation.id == Repository.installation_id)
        .where(PRAnalysis.id == analysis_id, GitHubInstallation.user_id == user.id)
    )).scalar_one_or_none()
    if analysis is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analysis not found")
    return analysis


# ------------------------------------------------------------------ serialisation

async def finding_counts(db: AsyncSession, analysis_ids: Iterable[uuid.UUID]) -> Dict[uuid.UUID, FindingCounts]:
    ids = list(analysis_ids)
    counts: Dict[uuid.UUID, FindingCounts] = {i: FindingCounts() for i in ids}
    if not ids:
        return counts
    rows = (await db.execute(
        select(Finding.pr_analysis_id, Finding.severity, Finding.category, Finding.kind, func.count(Finding.id))
        .where(Finding.pr_analysis_id.in_(ids))
        .group_by(Finding.pr_analysis_id, Finding.severity, Finding.category, Finding.kind)
    )).all()
    for analysis_id, severity, category, kind, count in rows:
        c = counts[analysis_id]
        c.total += count
        if kind == "confirmed_issue":
            c.confirmed += count
        else:
            c.potential += count
        c.by_severity[severity] = c.by_severity.get(severity, 0) + count
        c.by_category[category] = c.by_category.get(category, 0) + count
    return counts


def summarize_analysis(analysis: PRAnalysis, pr: PullRequest, counts: Optional[FindingCounts] = None) -> AnalysisSummary:
    return AnalysisSummary(
        id=analysis.id, status=analysis.status, phase=analysis.phase, progress=analysis.progress or 0,
        trigger=analysis.trigger, base_sha=analysis.base_sha, head_sha=analysis.head_sha,
        is_current=lifecycle.is_current(analysis, pr), risk_level=analysis.risk_level,
        risk_score=analysis.risk_score, total_findings=analysis.total_findings, counts=counts,
        error_message=analysis.error_message, attempts=analysis.attempts or 0, created_at=analysis.created_at,
        completed_at=analysis.completed_at,
    )


def pr_response(pr: PullRequest, repo_name: Optional[str], latest: Optional[AnalysisSummary],
                active: Optional[AnalysisSummary], cls=PullRequestResponse, **extra):
    return cls(
        id=pr.id, repository_id=pr.repository_id, repository_full_name=repo_name, pr_number=pr.pr_number,
        title=pr.title, author_username=pr.author_username, author_avatar_url=pr.author_avatar_url, state=pr.state,
        is_draft=pr.is_draft, base_branch=pr.base_branch, head_branch=pr.head_branch, base_sha=pr.base_sha,
        head_sha=pr.head_sha, head_repo_full_name=pr.head_repo_full_name, github_pr_url=pr.github_pr_url,
        additions=pr.additions, deletions=pr.deletions, changed_files=pr.changed_files,
        github_updated_at=pr.github_updated_at, created_at=pr.created_at, latest_analysis=latest,
        active_analysis=active, **extra,
    )


async def _analyses_by_pr(db: AsyncSession, pr_ids: List[uuid.UUID]) -> Dict[uuid.UUID, List[PRAnalysis]]:
    grouped: Dict[uuid.UUID, List[PRAnalysis]] = defaultdict(list)
    if not pr_ids:
        return grouped
    rows = (await db.execute(select(PRAnalysis).where(PRAnalysis.pull_request_id.in_(pr_ids))
                             .order_by(PRAnalysis.created_at.desc()))).scalars().all()
    for analysis in rows:
        grouped[analysis.pull_request_id].append(analysis)
    return grouped


def _latest_and_active(pr: PullRequest, analyses: List[PRAnalysis]):
    """The report to show (completed, for the PR's current commits) and any active run."""
    latest = next((a for a in analyses if a.id == pr.latest_analysis_id and a.status == "completed"
                   and lifecycle.is_current(a, pr)), None)
    if latest is None:
        latest = next((a for a in analyses if a.status == "completed" and lifecycle.is_current(a, pr)), None)
    if latest is None:
        # Fall back to the newest completed report (shown as outdated) or the newest attempt.
        latest = next((a for a in analyses if a.status == "completed"), None) or (analyses[0] if analyses else None)
    active = next((a for a in analyses if a.status in lifecycle.ACTIVE_STATUSES), None)
    return latest, active


def _github_error(exc: GitHubServiceError) -> HTTPException:
    if isinstance(exc, GitHubRateLimitError):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                             detail="GitHub rate limit reached. Please try again later.")
    if exc.status_code == 404:
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pull request not found on GitHub.")
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Could not read pull requests from GitHub.")


async def _installation_id(db: AsyncSession, repo: Repository) -> int:
    return (await db.execute(select(GitHubInstallation.installation_id)
                             .where(GitHubInstallation.id == repo.installation_id))).scalar_one()


async def _limit(limiter, user: User, message: str) -> None:
    result = await limiter.hit(str(user.id))
    if not result.allowed:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=message,
                            headers={"Retry-After": str(result.retry_after)})


# ------------------------------------------------------------------ repository routes

@repository_router.get("/{repo_id}/pull-requests", response_model=PullRequestListResponse,
                       summary="List a repository's pull requests with their latest analysis")
async def list_pull_requests(
    repo_id: uuid.UUID,
    state: str = Query("open", pattern="^(open|closed|merged|all)$"),
    skip: int = Query(0, ge=0, le=100_000),
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    repo = await get_owned_repository(db, current_user, repo_id)
    query = select(PullRequest).where(PullRequest.repository_id == repo.id)
    if state != "all":
        query = query.where(PullRequest.state == state)
    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    prs = (await db.execute(query.order_by(PullRequest.github_updated_at.desc().nulls_last(),
                                           PullRequest.pr_number.desc()).offset(skip).limit(limit))).scalars().all()
    grouped = await _analyses_by_pr(db, [p.id for p in prs])
    active_rows = [a for p in prs for a in grouped[p.id] if a.status in lifecycle.ACTIVE_STATUSES]
    await lifecycle.recover_analyses(db, active_rows)
    picks = {p.id: _latest_and_active(p, grouped[p.id]) for p in prs}
    counts = await finding_counts(db, [l.id for l, _ in picks.values() if l is not None])
    items = []
    for pr in prs:
        latest, active = picks[pr.id]
        items.append(pr_response(
            pr, repo.full_name,
            summarize_analysis(latest, pr, counts.get(latest.id)) if latest is not None else None,
            summarize_analysis(active, pr) if active is not None else None))
    return PullRequestListResponse(items=items, total=total, repository_indexed=repo.is_indexed,
                                   last_indexed_commit=repo.last_indexed_commit)


@repository_router.post("/{repo_id}/pull-requests/sync", response_model=SyncResponse,
                        summary="Read the repository's pull requests from GitHub (read-only)")
async def sync_pull_requests(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    repo = await get_owned_repository(db, current_user, repo_id)
    await _limit(pr_sync_rate_limiter, current_user, "Too many sync requests. Please wait a moment.")
    installation_id = await _installation_id(db, repo)
    try:
        items = await github_service.list_pull_requests(installation_id, repo.owner, repo.name, state="all",
                                                        max_pages=3)
    except GitHubServiceError as exc:
        logger.warning("PR sync failed for repository %s: %s", repo.id, type(exc).__name__)
        raise _github_error(exc) from None
    created = updated = superseded = 0
    for data in items:
        if not isinstance(data, dict):
            continue
        existing = (await db.execute(select(PullRequest.id).where(
            PullRequest.repository_id == repo.id, PullRequest.pr_number == data.get("number")))).scalar_one_or_none()
        pr, applied = await lifecycle.upsert_pull_request(db, repo, data)
        if pr is None or not applied:
            continue
        await db.flush()
        if existing is None:
            created += 1
        else:
            updated += 1
        superseded += await lifecycle.supersede_outdated(db, pr)
        if pr.state != "open":
            await lifecycle.cancel_active(db, pr, "The pull request was closed.")
    await db.commit()
    return SyncResponse(synced=len(items), created=created, updated=updated, superseded=superseded)


# ------------------------------------------------------------------ pull request routes

@pull_request_router.get("/{pr_id}", response_model=PullRequestDetailResponse,
                         summary="Pull request detail with analysis history")
async def get_pull_request(
    pr_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    pr = await get_owned_pull_request(db, current_user, pr_id)
    repo = await db.get(Repository, pr.repository_id)
    analyses = (await _analyses_by_pr(db, [pr.id]))[pr.id]
    await lifecycle.recover_analyses(db, [a for a in analyses if a.status in lifecycle.ACTIVE_STATUSES])
    latest, active = _latest_and_active(pr, analyses)
    counts = await finding_counts(db, [a.id for a in analyses])
    history = [summarize_analysis(a, pr, counts.get(a.id)) for a in analyses]
    return pr_response(
        pr, repo.full_name if repo else None,
        summarize_analysis(latest, pr, counts.get(latest.id)) if latest is not None else None,
        summarize_analysis(active, pr) if active is not None else None,
        cls=PullRequestDetailResponse, description=pr.description, analyses=history)


@pull_request_router.post("/{pr_id}/analyses", response_model=AnalysisRequestResponse,
                          status_code=status.HTTP_202_ACCEPTED,
                          summary="Analyse the pull request's current head (read-only)")
async def request_pull_request_analysis(
    pr_id: uuid.UUID,
    body: Optional[AnalysisRequest] = None,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    body = body or AnalysisRequest()
    pr = await get_owned_pull_request(db, current_user, pr_id)
    repo = await db.get(Repository, pr.repository_id)
    await _limit(pr_analysis_rate_limiter, current_user, "Too many analysis requests. Please wait a moment.")
    installation_id = await _installation_id(db, repo)
    try:
        data = await github_service.get_pull_request(installation_id, repo.owner, repo.name, pr.pr_number)
    except GitHubServiceError as exc:
        logger.warning("Could not refresh PR %s before analysis: %s", pr.id, type(exc).__name__)
        raise _github_error(exc) from None
    lifecycle.apply_pr_data(pr, data)
    await lifecycle.supersede_outdated(db, pr)
    existing = (await db.execute(select(PRAnalysis).where(
        PRAnalysis.pull_request_id == pr.id, PRAnalysis.base_sha == pr.base_sha,
        PRAnalysis.head_sha == pr.head_sha))).scalar_one_or_none()
    reuse = existing is not None and (existing.status in lifecycle.ACTIVE_STATUSES or (
        existing.status == "completed" and not body.force))
    if not reuse and not await lifecycle.repository_budget_left(db, repo.id):
        await db.commit()
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="The hourly analysis limit for this repository was reached.",
                            headers={"Retry-After": "600"})
    analysis, created = await lifecycle.request_analysis(db, pr, trigger="manual", user_id=current_user.id,
                                                         force=body.force)
    await db.commit()
    dispatched = False
    if created or lifecycle.needs_redispatch(analysis):
        dispatched = lifecycle.dispatch_analysis(analysis.id)
        if dispatched:
            await lifecycle.mark_dispatched(db, [analysis.id])
    await db.refresh(analysis)
    await db.refresh(pr)
    return AnalysisRequestResponse(analysis=summarize_analysis(analysis, pr), created=created, dispatched=dispatched)


# ------------------------------------------------------------------ analysis routes

@analysis_router.get("", response_model=HistoryResponse, summary="Analysis history across the user's repositories")
async def list_analyses(
    repository_id: Optional[uuid.UUID] = None,
    status_filter: Optional[str] = Query(None, alias="status",
                                         pattern="^(pending|running|completed|failed|cancelled|superseded)$"),
    skip: int = Query(0, ge=0, le=100_000),
    limit: int = Query(30, ge=1, le=100),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    query = (select(PRAnalysis, PullRequest, Repository.full_name)
             .join(PullRequest, PullRequest.id == PRAnalysis.pull_request_id)
             .join(Repository, Repository.id == PullRequest.repository_id)
             .join(GitHubInstallation, GitHubInstallation.id == Repository.installation_id)
             .where(GitHubInstallation.user_id == current_user.id))
    if repository_id is not None:
        query = query.where(Repository.id == repository_id)
    if status_filter:
        query = query.where(PRAnalysis.status == status_filter)
    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    rows = (await db.execute(query.order_by(PRAnalysis.created_at.desc()).offset(skip).limit(limit))).all()
    counts = await finding_counts(db, [a.id for a, _, _ in rows])
    items = [HistoryItem(**summarize_analysis(a, pr, counts.get(a.id)).model_dump(), pull_request_id=pr.id,
                         repository_id=pr.repository_id, repository_full_name=name, pr_number=pr.pr_number,
                         pr_title=pr.title) for a, pr, name in rows]
    return HistoryResponse(items=items, total=total)


@analysis_router.get("/{analysis_id}", response_model=AnalysisResponse, summary="Analysis report")
async def get_analysis(
    analysis_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    analysis = await get_owned_analysis(db, current_user, analysis_id)
    if analysis.status in lifecycle.ACTIVE_STATUSES:
        await lifecycle.recover_analyses(db, [analysis])
        await db.refresh(analysis)
    pr = await db.get(PullRequest, analysis.pull_request_id)
    files = (await db.execute(select(PRAnalysisFile).where(PRAnalysisFile.pr_analysis_id == analysis.id)
                              .order_by(PRAnalysisFile.path))).scalars().all()
    impacts = (await db.execute(select(ImpactRelationship).where(ImpactRelationship.pr_analysis_id == analysis.id)
                                .order_by(ImpactRelationship.source_file_path, ImpactRelationship.depth,
                                          ImpactRelationship.affected_file_path, ImpactRelationship.source_line)
                                .limit(200))).scalars().all()
    counts = await finding_counts(db, [analysis.id])
    summary = summarize_analysis(analysis, pr, counts.get(analysis.id))
    return AnalysisResponse(
        **summary.model_dump(), pull_request_id=pr.id, repository_id=pr.repository_id, pr_number=pr.pr_number,
        pr_title=pr.title, summary=analysis.summary, summary_source=analysis.summary_source,
        merge_base_sha=analysis.merge_base_sha, index_commit_sha=analysis.index_commit_sha, stats=analysis.stats,
        started_at=analysis.started_at,
        files=[AnalysisFileResponse(
            path=f.path, previous_path=f.previous_path, status=f.status, language=f.language, is_test=f.is_test,
            additions=f.additions, deletions=f.deletions, analyzed=f.analyzed, skip_reason=f.skip_reason,
            patch_truncated=f.patch_truncated, changed_symbols=f.changed_symbols,
            hunk_count=len(f.hunks or [])) for f in files],
        impacts=[ImpactResponse.model_validate(i) for i in impacts],
        current_head_sha=pr.head_sha,
        superseded_by_newer_commits=analysis.status == "superseded" or not summary.is_current,
    )


@analysis_router.get("/{analysis_id}/findings", response_model=List[FindingSchema], summary="Analysis findings")
async def list_findings(
    analysis_id: uuid.UUID,
    category: Optional[str] = Query(None, pattern="^(bug|security|performance|breaking_change|regression|missing_test)$"),
    severity: Optional[str] = Query(None, pattern="^(critical|high|medium|low|info)$"),
    kind: Optional[str] = Query(None, pattern="^(confirmed_issue|potential_risk)$"),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    analysis = await get_owned_analysis(db, current_user, analysis_id)
    query = select(Finding).where(Finding.pr_analysis_id == analysis.id)
    if category:
        query = query.where(Finding.category == category)
    if severity:
        query = query.where(Finding.severity == severity)
    if kind:
        query = query.where(Finding.kind == kind)
    rows = (await db.execute(query)).scalars().all()
    order = {s: i for i, s in enumerate(SEVERITIES)}
    rows = sorted(rows, key=lambda f: (order.get(f.severity, 9), f.kind != "confirmed_issue", f.file_path,
                                       f.start_line))
    return [FindingSchema.model_validate(f) for f in rows]


@analysis_router.get("/{analysis_id}/files/hunks", response_model=AnalysisFileHunksResponse,
                     summary="Stored diff hunks of one changed file")
async def get_file_hunks(
    analysis_id: uuid.UUID,
    path: str = Query(..., min_length=1, max_length=1024),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    analysis = await get_owned_analysis(db, current_user, analysis_id)
    file = (await db.execute(select(PRAnalysisFile).where(PRAnalysisFile.pr_analysis_id == analysis.id,
                                                          PRAnalysisFile.path == path))).scalar_one_or_none()
    if file is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found in this analysis")
    return AnalysisFileHunksResponse(path=file.path, status=file.status, hunks=file.hunks or [],
                                     redacted=file.skip_reason == "sensitive_filename" or (
                                         file.hunks is None and file.analyzed))


@analysis_router.post("/{analysis_id}/cancel", response_model=AnalysisSummary, summary="Cancel a pending/running analysis")
async def cancel_analysis(
    analysis_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    analysis = await get_owned_analysis(db, current_user, analysis_id)
    if analysis.status not in lifecycle.ACTIVE_STATUSES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only pending or running analyses can be cancelled.")
    analysis.status = "cancelled"
    analysis.lease_token = None  # a running worker loses its lease at its next heartbeat
    analysis.phase = None
    analysis.completed_at = lifecycle.utcnow()
    analysis.error_message = "Cancelled by the user."
    await db.commit()
    pr = await db.get(PullRequest, analysis.pull_request_id)
    return summarize_analysis(analysis, pr)
