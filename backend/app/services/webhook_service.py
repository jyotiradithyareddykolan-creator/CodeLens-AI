import logging
from typing import Any, Callable, Dict, List, Optional, Tuple
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import (
    GitHubInstallation,
    PullRequest,
    PRAnalysis,
    Repository,
    WebhookEvent,
)
from app.indexing.store import delete_repository_index
from app.pr_analysis.lifecycle import (
    AUTO_ACTIONS,
    cancel_active,
    dispatch_analysis,
    mark_dispatched,
    repository_budget_left,
    request_analysis,
    supersede_outdated,
    upsert_pull_request,
)
from app.services.github_service import is_git_sha
from app.services.installation_service import upsert_installation_from_webhook
from app.workers.celery_app import (
    INCREMENTAL_REINDEX_TASK_NAME,
    dispatch_registered_task,
)

logger = logging.getLogger(__name__)


class WebhookService:
    async def process_webhook(
        self,
        db: AsyncSession,
        delivery_id: str,
        event_type: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Processes an incoming GitHub webhook event with strict delivery idempotency.

        The delivery row is inserted first: the unique ``delivery_id`` makes concurrent
        duplicate deliveries fail atomically instead of being processed twice. Work
        that must only happen after the data is committed (sending Celery tasks) is
        collected by the handlers and run after ``commit``.
        """
        duplicate = {"status": "ignored", "reason": "duplicate", "delivery_id": delivery_id}
        # 1. Idempotency Check: check if delivery_id was already received
        existing = await db.execute(
            select(WebhookEvent).where(WebhookEvent.delivery_id == delivery_id)
        )
        if existing.scalar_one_or_none():
            logger.info("Duplicate webhook delivery ignored: %s", delivery_id)
            return duplicate

        # 2. Record WebhookEvent in database
        webhook_record = WebhookEvent(
            delivery_id=delivery_id,
            event_type=event_type,
            payload=payload,
            status="received",
        )
        db.add(webhook_record)
        try:
            await db.flush()
        except IntegrityError:
            # Same delivery processed concurrently by another request.
            await db.rollback()
            logger.info("Duplicate webhook delivery ignored (concurrent): %s", delivery_id)
            return duplicate

        action = payload.get("action", "")
        result_status = "processed"
        error_msg = None
        after_commit: List[Callable[[], Any]] = []

        try:
            # 3. Route event to specific handler (inside a savepoint, so a failing handler
            # leaves the delivery record intact and committed as "failed").
            async with db.begin_nested():
                if event_type == "installation":
                    await self._handle_installation_event(db, action, payload)
                elif event_type == "installation_repositories":
                    await self._handle_installation_repositories_event(db, action, payload)
                elif event_type == "pull_request":
                    await self._handle_pull_request_event(db, action, payload, after_commit)
                elif event_type == "push":
                    await self._handle_push_event(db, payload, after_commit)
                else:
                    logger.info(f"Unhandled webhook event type: {event_type}.{action}")
                    result_status = "ignored"

        except Exception as e:
            logger.error(f"Error handling webhook {event_type}.{action} ({delivery_id}): {type(e).__name__}",
                         exc_info=True)
            result_status = "failed"
            error_msg = str(e)[:500]
            after_commit = []

        webhook_record.status = result_status
        webhook_record.error_message = error_msg
        await db.commit()

        # 4. Only now that the data is committed: send tasks.
        for action_fn in after_commit:
            try:
                await action_fn()
            except Exception as exc:  # never fail the delivery after it was committed
                logger.warning("Post-commit webhook action failed: %s", type(exc).__name__)

        return {
            "status": result_status,
            "event_type": event_type,
            "action": action,
            "delivery_id": delivery_id,
            "error": error_msg if settings.DEBUG else None,
        }

    async def _handle_installation_event(
        self, db: AsyncSession, action: str, payload: Dict[str, Any]
    ) -> None:
        """Handles installation.created / new_permissions_accepted / deleted."""
        installation_data = payload.get("installation", {})
        inst_id = installation_data.get("id")
        if not inst_id:
            return

        if action in ("created", "new_permissions_accepted", "unsuspend"):
            await upsert_installation_from_webhook(db, payload)
        elif action == "deleted":
            stmt = select(GitHubInstallation).where(GitHubInstallation.installation_id == inst_id)
            result = await db.execute(stmt)
            inst = result.scalar_one_or_none()
            if inst:
                await db.delete(inst)
                logger.info(f"Removed GitHub Installation {inst_id}")

    async def _handle_installation_repositories_event(
        self, db: AsyncSession, action: str, payload: Dict[str, Any]
    ) -> None:
        """Handles installation_repositories.added, installation_repositories.removed."""
        inst_id = payload.get("installation", {}).get("id")
        if not inst_id:
            return

        if action == "removed":
            removed_repos = payload.get("repositories_removed", [])
            for r in removed_repos:
                repo_gh_id = r.get("id")
                if repo_gh_id:
                    stmt = select(Repository).where(Repository.github_repo_id == repo_gh_id)
                    res = await db.execute(stmt)
                    repo = res.scalar_one_or_none()
                    if repo:
                        await delete_repository_index(db, repo.id)
                        await db.delete(repo)
                        logger.info(f"Disconnected removed repository {r.get('full_name')}")

    async def _handle_pull_request_event(
        self, db: AsyncSession, action: str, payload: Dict[str, Any],
        after_commit: List[Callable[[], Any]],
    ) -> None:
        """
        Handles pull_request events.

        * The payload's installation must be the repository's installation.
        * Events older than the stored PR state (GitHub ``updated_at``) are not applied.
        * opened / synchronize / reopened / ready_for_review (and edited with a new base
          branch) request an analysis of the PR's current base/head; older active
          analyses are superseded. closed cancels active analyses.
        """
        pr_data = payload.get("pull_request", {})
        repo_data = payload.get("repository", {})
        repo_gh_id = repo_data.get("id")

        if not repo_gh_id or not isinstance(pr_data, dict) or not pr_data:
            return

        # Find repository in database
        stmt = select(Repository).where(Repository.github_repo_id == repo_gh_id)
        result = await db.execute(stmt)
        repo = result.scalar_one_or_none()
        if not repo:
            logger.info("Received PR event for an unconnected repository")
            return

        if not await self._installation_matches(db, repo, payload):
            logger.warning("Ignored PR event whose installation does not own repository %s", repo.id)
            return

        pr, applied = await upsert_pull_request(db, repo, pr_data)
        if pr is None:
            return
        await db.flush()
        if not applied:
            logger.info("Ignored out-of-order PR event for PR #%s (%s)", pr.pr_number, action)
            return

        if action == "closed":
            await cancel_active(db, pr, "The pull request was closed.")
            return

        base_changed = action == "edited" and isinstance((payload.get("changes") or {}).get("base"), dict)
        if action not in AUTO_ACTIONS and not base_changed:
            return

        await supersede_outdated(db, pr)
        if not settings.PR_ANALYSIS_AUTO or pr.state != "open":
            return
        if pr.is_draft and not settings.PR_ANALYSIS_ANALYZE_DRAFTS:
            return
        if not await repository_budget_left(db, repo.id):
            logger.warning("Hourly PR analysis limit reached for repository %s; PR #%s not analysed",
                           repo.id, pr.pr_number)
            return

        analysis, created = await request_analysis(db, pr, trigger="webhook")
        if created:
            countdown = settings.PR_ANALYSIS_SYNC_DELAY_SECONDS if action == "synchronize" else 0
            analysis_id = analysis.id

            async def send() -> None:
                if self._dispatch(analysis_id, countdown):
                    logger.info("Enqueued PR analysis for PR #%s (analysis %s)", pr.pr_number, analysis_id)
                    await mark_dispatched(db, [analysis_id])

            after_commit.append(send)

    @staticmethod
    def _dispatch(analysis_id: Any, countdown: int = 0) -> bool:
        if settings.ENVIRONMENT == "testing":
            return False
        return dispatch_analysis(analysis_id, countdown)

    @staticmethod
    async def _installation_matches(db: AsyncSession, repo: Repository, payload: Dict[str, Any]) -> bool:
        payload_installation = (payload.get("installation") or {}).get("id")
        if not isinstance(payload_installation, int):
            return False
        owner_installation = (await db.execute(
            select(GitHubInstallation.installation_id).where(GitHubInstallation.id == repo.installation_id)
        )).scalar_one_or_none()
        return owner_installation == payload_installation

    async def _handle_push_event(
        self, db: AsyncSession, payload: Dict[str, Any], after_commit: Optional[List[Callable[[], Any]]] = None,
    ) -> None:
        """Handles push webhook event to trigger incremental indexing."""
        repo_data = payload.get("repository", {})
        repo_gh_id = repo_data.get("id")

        if not repo_gh_id:
            return

        stmt = select(Repository).where(Repository.github_repo_id == repo_gh_id)
        result = await db.execute(stmt)
        repo = result.scalar_one_or_none()
        if not repo:
            return

        target = push_target(repo, payload)
        if target is not None:
            head_commit, branch_name = target
            if settings.ENVIRONMENT != "testing":
                async def send() -> None:
                    self._send_push(repo.id, repo.full_name, head_commit, branch_name)

                if after_commit is not None:
                    after_commit.append(send)
                else:
                    await send()

    @staticmethod
    def _send_push(repo_id: Any, full_name: str, head_commit: Any, branch: Optional[str] = None) -> None:
        try:
            dispatched = dispatch_registered_task(INCREMENTAL_REINDEX_TASK_NAME, str(repo_id), head_commit, branch)
            if dispatched:
                logger.info(f"Enqueued incremental reindex for {full_name} at {head_commit}")
            else:
                logger.error(
                    "Incremental indexing task is not registered; push was recorded without dispatch: %s",
                    INCREMENTAL_REINDEX_TASK_NAME,
                )
        except Exception as e:
            logger.warning(f"Failed to enqueue Celery push task: {type(e).__name__}")

def push_target(repo: Repository, payload: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """``(commit_sha, branch)`` to index for a push event, or None.

    Pushes are followed on the branch the repository is indexed from (``indexed_ref``,
    the default branch until another branch was indexed). Branch deletions, tags and
    malformed SHAs are ignored. Force-pushes are indexed like any push: change detection
    compares blob SHAs with the published snapshot, so rewritten history is safe.
    """
    ref = payload.get("ref")
    after = payload.get("after")
    if not isinstance(ref, str) or not ref.startswith("refs/heads/") or payload.get("deleted"):
        return None
    if not is_git_sha(after) or after == "0" * 40:
        return None
    branch = ref[len("refs/heads/"):]
    return (after, branch) if branch == (repo.indexed_ref or repo.default_branch) else None


webhook_service = WebhookService()
