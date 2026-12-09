"""Run one PR analysis: claim, execute the workflow, classify failures.

Retry policy (``PR_ANALYSIS_MAX_ATTEMPTS``): GitHub rate limits, 5xx responses,
network errors and the task's soft time limit put the analysis back to ``pending``
with an exponential delay (or GitHub's ``Retry-After``). Errors that will not change
on retry (repository or commits not found, invalid SHAs) fail immediately. AI
reviewer failures never fail the analysis; the report lists the affected categories.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Optional

import httpx
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import select

from app.core.config import settings
from app.models import GitHubInstallation, PRAnalysis, PullRequest, Repository
from app.pr_analysis import lifecycle
from app.pr_analysis.changes import HeadMovedError
from app.pr_analysis.reviewers import GeminiReviewClient, ReviewClient
from app.pr_analysis.workflow import AnalysisDeps, LeaseLostError, get_graph
from app.services.github_service import GitHubNotFoundError, GitHubRateLimitError, GitHubServiceError

logger = logging.getLogger(__name__)

MAX_RETRY_DELAY_SECONDS = 600


@dataclass
class RunOutcome:
    status: str  # completed, superseded, retry, failed, skipped, lost
    message: str = ""
    retry_after: Optional[float] = None


def default_review_client() -> Optional[ReviewClient]:
    if not settings.PR_ANALYSIS_LLM_ENABLED or not settings.GEMINI_API_KEY:
        return None
    return GeminiReviewClient()


def ai_disabled_reason() -> Optional[str]:
    if not settings.PR_ANALYSIS_LLM_ENABLED:
        return "AI reviewers are disabled (PR_ANALYSIS_LLM_ENABLED=false)."
    if not settings.GEMINI_API_KEY:
        return "AI reviewers are not configured (GEMINI_API_KEY is not set)."
    return None


def retry_delay(attempt: int, hint: Optional[float] = None) -> float:
    if hint is not None and hint > 0:
        return min(MAX_RETRY_DELAY_SECONDS, hint)
    return min(MAX_RETRY_DELAY_SECONDS, 30 * 2 ** max(0, attempt - 1))


def _classify(exc: BaseException) -> tuple:
    """``(retryable, user_message, retry_after)`` for an exception from the workflow."""
    if isinstance(exc, GitHubRateLimitError):
        return True, "GitHub rate limit reached.", exc.retry_after_seconds
    if isinstance(exc, GitHubNotFoundError):
        return False, "The pull request's commits are not accessible to the GitHub App.", None
    if isinstance(exc, GitHubServiceError):
        if exc.status_code is None or exc.status_code >= 500 or exc.status_code in (408, 429):
            return True, "GitHub is temporarily unavailable.", None
        if exc.status_code in (401, 403):
            return False, "The GitHub App cannot read this pull request (check its installation and permissions).", None
        if exc.status_code == 404:
            return False, "The pull request or its commits were not found on GitHub.", None
        return False, "GitHub rejected a request for this pull request.", None
    if isinstance(exc, (httpx.TransportError, httpx.TimeoutException)):
        return True, "Could not reach GitHub.", None
    if isinstance(exc, SoftTimeLimitExceeded):
        return True, "The analysis took too long and will be retried.", None
    return False, "The analysis failed because of an internal error.", None


async def run_pr_analysis(analysis_id: str, session_factory: Any = None, github: Any = None,
                          review_client_factory: Optional[Callable[[], Optional[ReviewClient]]] = None) -> RunOutcome:
    from app.services.github_service import github_service
    from app.workers.tasks import _session_factory

    engine = None
    if session_factory is None:
        engine, session_factory = _session_factory()
    github = github or github_service
    factory = review_client_factory or default_review_client
    try:
        return await _run(uuid.UUID(analysis_id), session_factory, github, factory)
    finally:
        if engine is not None:
            await engine.dispose()


async def _run(analysis_id: uuid.UUID, session_factory, github, factory) -> RunOutcome:
    async with session_factory() as session:
        token = await lifecycle.claim(session, analysis_id)
        if token is None:
            return RunOutcome("skipped", "Analysis is not pending or is owned by another worker.")
        analysis = (await session.execute(select(PRAnalysis).where(PRAnalysis.id == analysis_id))).scalar_one()
        pr = await session.get(PullRequest, analysis.pull_request_id)
        repo = await session.get(Repository, pr.repository_id) if pr is not None else None
        installation = await session.get(GitHubInstallation, repo.installation_id) if repo is not None else None
        if pr is None or repo is None or installation is None:
            await lifecycle.finish_failed(session, analysis_id, token, "The repository is no longer connected.")
            return RunOutcome("failed", "repository missing")
        if not lifecycle.is_current(analysis, pr):
            await lifecycle.finish_superseded(session, analysis_id, token,
                                              "The pull request has newer commits than this analysis.")
            return RunOutcome("superseded")
        attempts = analysis.attempts

    beat_lock = asyncio.Lock()  # parallel reviewer branches report progress one at a time

    async def beat(phase: str, progress: int) -> bool:
        async with beat_lock:
            async with session_factory() as s:
                return await lifecycle.heartbeat(s, analysis_id, token, phase, progress)

    client = factory()
    deps = AnalysisDeps(
        session_factory=session_factory, github=github, review_client=client, analysis_id=analysis_id,
        lease_token=token, pull_request_id=pr.id, repository_id=repo.id,
        installation_id=installation.installation_id, owner=repo.owner, repo_name=repo.name,
        full_name=repo.full_name, pr_number=pr.pr_number, base_sha=analysis.base_sha, head_sha=analysis.head_sha,
        title=pr.title, description=pr.description,
        repo_indexed=bool(repo.is_indexed and repo.last_indexed_commit), index_commit=repo.last_indexed_commit,
        heartbeat=beat, ai_disabled_reason=None if client is not None else (ai_disabled_reason()
                                                                              or "AI reviewers are not available."),
    )
    try:
        state = await get_graph().ainvoke({"deps": deps})
    except LeaseLostError:
        logger.info("PR analysis %s lost its lease (cancelled or superseded)", analysis_id)
        return RunOutcome("lost")
    except HeadMovedError as exc:
        async with session_factory() as s:
            await lifecycle.finish_superseded(s, analysis_id, token, str(exc))
        return RunOutcome("superseded")
    except BaseException as exc:  # noqa: BLE001 - classified below; KeyboardInterrupt etc. re-raised
        if not isinstance(exc, Exception):
            raise
        retryable, message, hint = _classify(exc)
        logger.warning("PR analysis %s failed (attempt %d): %s", analysis_id, attempts, type(exc).__name__,
                       exc_info=not retryable and not isinstance(exc, GitHubServiceError))
        async with session_factory() as s:
            if retryable and attempts < settings.PR_ANALYSIS_MAX_ATTEMPTS:
                delay = retry_delay(attempts, hint)
                if await lifecycle.schedule_retry(s, analysis_id, token, delay, f"Retrying: {message}"):
                    return RunOutcome("retry", message, delay)
                return RunOutcome("lost")
            await lifecycle.finish_failed(s, analysis_id, token, message)
        return RunOutcome("failed", message)

    if state.get("superseded"):
        async with session_factory() as s:
            pr_row = await s.get(PullRequest, deps.pull_request_id)
            if pr_row is not None and state.get("github_pr"):
                lifecycle.apply_pr_data(pr_row, state["github_pr"])
                await s.commit()
            await lifecycle.finish_superseded(s, analysis_id, token, state.get("superseded_reason")
                                              or "The pull request has newer commits than this analysis.")
        return RunOutcome("superseded")
    return RunOutcome("completed")
