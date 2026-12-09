"""Analysis lifecycle: PR upserts, de-duplication, superseding, claiming and recovery.

Invariants
* One ``PRAnalysis`` per (pull request, base SHA, head SHA) (unique index). Repeated
  webhook deliveries, reopen events and double clicks reuse it.
* When a PR's head or base moves, active analyses of the old commits become
  ``superseded``; their results can never become the current report.
* Workers claim an analysis with one conditional UPDATE that sets a fresh lease token;
  every later write is conditional on that token, so a cancelled, superseded or
  re-claimed analysis cannot be overwritten by a slow worker.
* Tasks are sent only after the transaction that created the analysis committed.
* A pending analysis whose task message was lost is re-sent, and a running one whose
  worker stopped sending heartbeats is recovered (``recover_analyses``).
"""

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import Finding, ImpactRelationship, PRAnalysis, PRAnalysisFile, PullRequest, Repository

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("pending", "running")
FINAL_STATUSES = ("completed", "failed", "cancelled", "superseded")
AUTO_ACTIONS = ("opened", "synchronize", "reopened", "ready_for_review")
# A pending analysis not picked up for this long may have lost its task message.
RESEND_AFTER_SECONDS = 60


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)  # SQLite returns naive datetimes
    return value


def parse_github_time(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _str(value: Any, limit: int) -> Optional[str]:
    return value[:limit] if isinstance(value, str) else None


def _int(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# ------------------------------------------------------------------ PR records

def apply_pr_data(pr: PullRequest, data: Dict[str, Any]) -> bool:
    """Copy GitHub PR fields onto ``pr`` unless ``data`` is older than what is stored.

    Returns ``False`` (nothing changed) for out-of-order data, so a late, older event
    can never move ``head_sha`` back to an earlier commit.
    """
    incoming = parse_github_time(data.get("updated_at"))
    stored = aware(pr.github_updated_at)
    if stored is not None and incoming is not None and incoming < stored:
        return False
    if stored is not None and incoming is None:
        return False  # cannot order it: keep the known-newer state
    base, head = data.get("base") or {}, data.get("head") or {}
    pr.title = _str(data.get("title"), 512) or pr.title or f"PR #{pr.pr_number}"
    pr.description = data.get("body") if isinstance(data.get("body"), str) else None
    user = data.get("user") or {}
    pr.author_username = _str(user.get("login"), 255) or pr.author_username or "unknown"
    pr.author_avatar_url = _str(user.get("avatar_url"), 2048)
    pr.base_branch = _str(base.get("ref"), 255) or pr.base_branch or ""
    pr.head_branch = _str(head.get("ref"), 255) or pr.head_branch or ""
    pr.base_sha = _str(base.get("sha"), 100) or pr.base_sha or ""
    pr.head_sha = _str(head.get("sha"), 100) or pr.head_sha or ""
    pr.head_repo_full_name = _str((head.get("repo") or {}).get("full_name"), 512)
    pr.github_pr_url = _str(data.get("html_url"), 2048) or pr.github_pr_url
    pr.is_draft = bool(data.get("draft"))
    for field in ("additions", "deletions", "changed_files"):
        value = _int(data.get(field))
        if value is not None:
            setattr(pr, field, value)
    pr.merged_at = parse_github_time(data.get("merged_at"))
    pr.closed_at = parse_github_time(data.get("closed_at"))
    if data.get("state") == "closed":
        pr.state = "merged" if (data.get("merged") or pr.merged_at) else "closed"
    else:
        pr.state = "open"
    if incoming is not None:
        pr.github_updated_at = incoming
    return True


async def upsert_pull_request(db: AsyncSession, repo: Repository, data: Dict[str, Any]) -> Tuple[Optional[PullRequest], bool]:
    """Create or update the PR row. Returns ``(pr, applied)``; flushes, never commits."""
    number = _int(data.get("number"))
    if number is None:
        return None, False
    pr = (await db.execute(select(PullRequest).where(
        PullRequest.repository_id == repo.id, PullRequest.pr_number == number))).scalar_one_or_none()
    if pr is None:
        pr = PullRequest(repository_id=repo.id, pr_number=number, title="", author_username="unknown",
                         base_branch="", head_branch="", base_sha="", head_sha="")
        apply_pr_data(pr, data)
        try:
            async with db.begin_nested():
                db.add(pr)
        except IntegrityError:
            # Created concurrently by another delivery / sync: update that row instead.
            pr = (await db.execute(select(PullRequest).where(
                PullRequest.repository_id == repo.id, PullRequest.pr_number == number))).scalar_one()
            return pr, apply_pr_data(pr, data)
        return pr, True
    return pr, apply_pr_data(pr, data)


# ------------------------------------------------------------------ analyses

def is_current(analysis: PRAnalysis, pr: PullRequest) -> bool:
    return analysis.head_sha == pr.head_sha and analysis.base_sha == pr.base_sha


async def supersede_outdated(db: AsyncSession, pr: PullRequest) -> int:
    """Mark active analyses of commits other than the PR's current base/head superseded."""
    result = await db.execute(
        update(PRAnalysis)
        .where(PRAnalysis.pull_request_id == pr.id, PRAnalysis.status.in_(ACTIVE_STATUSES),
               or_(PRAnalysis.head_sha != pr.head_sha, PRAnalysis.base_sha != pr.base_sha))
        .values(status="superseded", lease_token=None, phase=None, completed_at=utcnow(), updated_at=utcnow(),
                error_message="Newer commits were pushed to the pull request.")
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0


async def cancel_active(db: AsyncSession, pr: PullRequest, message: str) -> int:
    result = await db.execute(
        update(PRAnalysis)
        .where(PRAnalysis.pull_request_id == pr.id, PRAnalysis.status.in_(ACTIVE_STATUSES))
        .values(status="cancelled", lease_token=None, phase=None, completed_at=utcnow(), updated_at=utcnow(),
                error_message=message)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0


async def analyses_started_last_hour(db: AsyncSession, repository_id: uuid.UUID) -> int:
    since = utcnow() - timedelta(hours=1)
    return int((await db.execute(
        select(func.count(PRAnalysis.id)).join(PullRequest, PullRequest.id == PRAnalysis.pull_request_id)
        .where(PullRequest.repository_id == repository_id, PRAnalysis.dispatched_at >= since)
    )).scalar_one())


async def repository_budget_left(db: AsyncSession, repository_id: uuid.UUID) -> bool:
    limit = settings.PR_ANALYSIS_REPO_HOURLY_LIMIT
    return limit <= 0 or await analyses_started_last_hour(db, repository_id) < limit


async def _clear_results(db: AsyncSession, analysis_id: uuid.UUID) -> None:
    for model in (Finding, PRAnalysisFile, ImpactRelationship):
        await db.execute(delete(model).where(model.pr_analysis_id == analysis_id))


def _reset(analysis: PRAnalysis, trigger: str, user_id: Optional[uuid.UUID]) -> None:
    analysis.status = "pending"
    analysis.trigger = trigger
    analysis.requested_by_user_id = user_id
    for attr in ("summary", "completed_at", "error_message", "phase", "lease_token", "started_at", "heartbeat_at",
                 "next_retry_at", "dispatched_at", "merge_base_sha", "index_commit_sha", "risk_level",
                 "risk_score", "summary_source", "stats"):
        setattr(analysis, attr, None)
    analysis.attempts = 0
    analysis.progress = 0
    analysis.total_findings = 0


async def request_analysis(db: AsyncSession, pr: PullRequest, *, trigger: str,
                           user_id: Optional[uuid.UUID] = None, force: bool = False) -> Tuple[PRAnalysis, bool]:
    """Return the analysis for the PR's current base/head, creating or resetting it.

    ``created`` is True when the caller must dispatch a task after committing. An
    active analysis is returned as is; a completed one is re-run only with ``force``;
    failed, cancelled and superseded ones are reset. Flushes, never commits.
    """
    await supersede_outdated(db, pr)
    existing = (await db.execute(select(PRAnalysis).where(
        PRAnalysis.pull_request_id == pr.id, PRAnalysis.base_sha == pr.base_sha,
        PRAnalysis.head_sha == pr.head_sha))).scalar_one_or_none()
    if existing is not None:
        if existing.status in ACTIVE_STATUSES or (existing.status == "completed" and not force):
            return existing, False
        await _clear_results(db, existing.id)
        if pr.latest_analysis_id == existing.id and existing.status == "completed":
            pr.latest_analysis_id = None
        _reset(existing, trigger, user_id)
        await db.flush()
        return existing, True
    analysis = PRAnalysis(pull_request_id=pr.id, base_sha=pr.base_sha, head_sha=pr.head_sha,
                          status="pending", trigger=trigger, requested_by_user_id=user_id)
    try:
        async with db.begin_nested():
            db.add(analysis)
    except IntegrityError:
        # A concurrent delivery created it first.
        existing = (await db.execute(select(PRAnalysis).where(
            PRAnalysis.pull_request_id == pr.id, PRAnalysis.base_sha == pr.base_sha,
            PRAnalysis.head_sha == pr.head_sha))).scalar_one()
        return existing, False
    return analysis, True


# ------------------------------------------------------------------ dispatch

def dispatch_analysis(analysis_id: uuid.UUID, countdown: int = 0) -> bool:
    """Send the analysis task. Call only after the creating transaction committed."""
    from app.workers.celery_app import ANALYZE_PULL_REQUEST_TASK_NAME, celery_app

    if ANALYZE_PULL_REQUEST_TASK_NAME not in celery_app.tasks:
        logger.error("PR analysis task is not registered; analysis %s stays pending", analysis_id)
        return False
    try:
        celery_app.send_task(ANALYZE_PULL_REQUEST_TASK_NAME, args=[str(analysis_id)],
                             countdown=max(0, countdown) or None, queue=settings.PR_ANALYSIS_QUEUE)
    except Exception as exc:  # broker unreachable / misconfigured
        logger.warning("Could not dispatch PR analysis %s: %s", analysis_id, type(exc).__name__)
        return False
    return True


async def mark_dispatched(db: AsyncSession, analysis_ids: Iterable[uuid.UUID]) -> None:
    ids = list(analysis_ids)
    if ids:
        await db.execute(update(PRAnalysis).where(PRAnalysis.id.in_(ids), PRAnalysis.status == "pending")
                         .values(dispatched_at=utcnow()).execution_options(synchronize_session=False))
        await db.commit()


def needs_redispatch(analysis: PRAnalysis, now: Optional[datetime] = None) -> bool:
    if analysis.status != "pending":
        return False
    now = now or utcnow()
    retry_at = aware(analysis.next_retry_at)
    if retry_at is not None and retry_at > now:
        return False
    last = aware(analysis.dispatched_at) or aware(analysis.updated_at) or aware(analysis.created_at)
    if retry_at is not None and (last is None or retry_at > last):
        last = retry_at
    return last is None or now - last >= timedelta(seconds=RESEND_AFTER_SECONDS)


def is_stale_running(analysis: PRAnalysis, now: Optional[datetime] = None) -> bool:
    if analysis.status != "running":
        return False
    last = aware(analysis.heartbeat_at) or aware(analysis.started_at) or aware(analysis.updated_at)
    return last is not None and (now or utcnow()) - last > timedelta(minutes=settings.PR_ANALYSIS_STALE_MINUTES)


async def recover_analyses(db: AsyncSession, analyses: Iterable[PRAnalysis], dispatch=None) -> List[uuid.UUID]:
    """Recover stuck analyses (called when they are read). Commits if anything changed.

    Running analyses without a heartbeat are reset to pending (or failed after the
    last attempt); pending analyses whose message may be lost are re-sent.
    """
    dispatch = dispatch or dispatch_analysis
    now = utcnow()
    changed = False
    to_send: List[PRAnalysis] = []
    for analysis in analyses:
        if is_stale_running(analysis, now):
            changed = True
            analysis.lease_token = None
            analysis.phase = None
            if analysis.attempts >= settings.PR_ANALYSIS_MAX_ATTEMPTS:
                analysis.status = "failed"
                analysis.completed_at = now
                analysis.error_message = "The analysis worker stopped responding."
                continue
            analysis.status = "pending"
            analysis.next_retry_at = None
            analysis.dispatched_at = None
            analysis.error_message = "Retrying: the analysis worker stopped responding."
            to_send.append(analysis)
            continue
        if needs_redispatch(analysis, now):
            to_send.append(analysis)
    if changed:
        await db.commit()
    sent: List[uuid.UUID] = []
    for analysis in to_send:
        if dispatch(analysis.id):
            sent.append(analysis.id)
    if sent:
        await mark_dispatched(db, sent)
    return sent


# ------------------------------------------------------------------ worker-side state changes

async def claim(db: AsyncSession, analysis_id: uuid.UUID) -> Optional[str]:
    """Atomically move a due pending (or stale running) analysis to running.

    Returns the new lease token, or ``None`` if another worker owns it or it is no
    longer active. Commits.
    """
    now = utcnow()
    token = uuid.uuid4().hex
    stale_before = now - timedelta(minutes=settings.PR_ANALYSIS_STALE_MINUTES)
    result = await db.execute(
        update(PRAnalysis)
        .where(PRAnalysis.id == analysis_id, or_(
            and_(PRAnalysis.status == "pending",
                 or_(PRAnalysis.next_retry_at.is_(None), PRAnalysis.next_retry_at <= now)),
            and_(PRAnalysis.status == "running", PRAnalysis.heartbeat_at < stale_before),
        ))
        .values(status="running", lease_token=token, attempts=PRAnalysis.attempts + 1, started_at=now,
                heartbeat_at=now, phase="starting", progress=0, next_retry_at=None, error_message=None,
                updated_at=now)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return token if result.rowcount == 1 else None


async def _leased_update(db: AsyncSession, analysis_id: uuid.UUID, token: str, **values: Any) -> bool:
    values.setdefault("updated_at", utcnow())
    result = await db.execute(
        update(PRAnalysis)
        .where(PRAnalysis.id == analysis_id, PRAnalysis.lease_token == token, PRAnalysis.status == "running")
        .values(**values).execution_options(synchronize_session=False)
    )
    await db.commit()
    return result.rowcount == 1


async def heartbeat(db: AsyncSession, analysis_id: uuid.UUID, token: str, phase: str, progress: int) -> bool:
    """Record progress. ``False`` means the lease was lost (cancelled / superseded)."""
    return await _leased_update(db, analysis_id, token, phase=phase, progress=max(0, min(100, progress)),
                                heartbeat_at=utcnow())


async def schedule_retry(db: AsyncSession, analysis_id: uuid.UUID, token: str, delay_seconds: float,
                         message: str) -> bool:
    now = utcnow()
    return await _leased_update(db, analysis_id, token, status="pending", lease_token=None, phase=None,
                                next_retry_at=now + timedelta(seconds=max(1.0, delay_seconds)),
                                dispatched_at=now, error_message=message[:500])


async def finish_failed(db: AsyncSession, analysis_id: uuid.UUID, token: str, message: str) -> bool:
    return await _leased_update(db, analysis_id, token, status="failed", lease_token=None, phase=None,
                                completed_at=utcnow(), error_message=message[:500])


async def finish_superseded(db: AsyncSession, analysis_id: uuid.UUID, token: str, message: str) -> bool:
    return await _leased_update(db, analysis_id, token, status="superseded", lease_token=None, phase=None,
                                completed_at=utcnow(), error_message=message[:500])
