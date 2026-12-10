"""End-to-end repository indexing (Phase 3, extended in Phase 7).

``IndexingPipeline.run(job_id)`` executes one job:

1. claim the job atomically with a *lease* (queued -> running; or take over a running
   job whose lease expired after a worker crash); otherwise exit (idempotent)
2. pin the target commit (the job's pinned SHA, or resolve the requested ref)
3. list the tree at that commit (metadata only) and compute a :class:`ChangeSet`
   against the published snapshot (blob SHAs; renames from GitHub's compare API or
   identical blobs)
4. download, screen, parse and chunk only the files that need it; identical renames
   are moved without downloading; unchanged files are not touched
5. embed only chunk texts whose vector is not stored for the current embedding
   configuration (saved after every batch, so a retry never pays twice)
6. publish: one transaction locks the repository, re-checks the lease, the base
   snapshot and the target commit, then applies files, chunks, symbols, dependency
   graph and job result together. A failure leaves the previous snapshot intact.

Between stages the job checks its lease (a worker that lost it stops without writing)
and the repository's target commit: when a newer commit was requested, the job hands
over to a successor job instead of publishing a stale snapshot. Work already done is
not lost: embeddings are cached per repository and reused by the successor.

Rate limits and transient failures re-queue the job (keeping its slot) and return a
retry delay for the Celery task; after ``INDEX_MAX_ATTEMPTS`` the job fails. Errors
stored on the job are short, sanitized messages.
"""

import asyncio
import logging
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import and_, exists, func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import settings
from app.graph.build import RESOLVER_VERSION
from app.indexing.changes import (
    INDEX_PIPELINE_VERSION,
    ChangeSet,
    TargetFile,
    compare_renames,
    detect_changes,
    stored_from_rows,
)
from app.indexing.chunking import chunk_file
from app.indexing.discovery import DiscoveredFile, DiscoveryError, discover_files, load_file
from app.indexing.embeddings import (
    EmbeddingConfigurationError,
    EmbeddingError,
    EmbeddingInput,
    EmbeddingRateLimitError,
    EmbeddingUnavailableError,
    GeminiEmbedder,
    chunk_input,
    chunk_title,
    document_input,
)
from app.indexing.file_filter import SkipReason
from app.indexing.jobs import IndexingDispatchError, dispatch_index_job, lease_expiry, new_lease_token, utcnow
from app.indexing.parsing import parse_file
from app.indexing.store import (
    EmbeddingDimensionMismatchError,
    FileIndexData,
    FileMove,
    RepositoryGoneError,
    SkippedFile,
    apply_snapshot,
    existing_embedding_keys,
    load_snapshot_files,
    lock_repository,
    save_embeddings,
    verify_embedding_dimensions,
)
from app.models import ChunkEmbedding, CodeChunk, GitHubInstallation, IndexedFile, IndexingJob, Repository
from app.services.github_service import (
    GitHubNotFoundError,
    GitHubRateLimitError,
    GitHubService,
    GitHubServiceError,
)

logger = logging.getLogger(__name__)

PROGRESS_DISCOVERY = 5.0
PROGRESS_FILES_END = 60.0
PROGRESS_EMBED_END = 95.0
RENAMES_IN_STATS = 50


class _Retryable(Exception):
    def __init__(self, message: str, delay: float):
        super().__init__(message)
        self.delay = delay


class _Fatal(Exception):
    pass


class _LeaseLost(Exception):
    """Another worker owns the job now (or it was abandoned): stop without writing."""


class _Superseded(Exception):
    def __init__(self, target_commit: str, target_ref: Optional[str]):
        super().__init__(f"superseded by {target_commit[:12]}")
        self.target_commit = target_commit
        self.target_ref = target_ref


@dataclass
class JobOutcome:
    status: str  # succeeded | failed | retry | skipped | superseded
    retry_after: Optional[float] = None
    message: Optional[str] = None
    successor_job_id: Optional[str] = None


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    from datetime import timezone

    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


class IndexingPipeline:
    def __init__(
        self,
        session_factory: async_sessionmaker,
        github: GitHubService,
        embedder_factory: Callable[[], Optional[GeminiEmbedder]],
        dispatch: Callable[[uuid.UUID], str] = dispatch_index_job,
    ):
        self.sessions = session_factory
        self.github = github
        self.embedder_factory = embedder_factory
        self.dispatch = dispatch
        self.lease: Optional[str] = None

    # ---------------------------------------------------------------- job state (fenced)

    async def _claim(self, job_id: uuid.UUID) -> bool:
        token = new_lease_token()
        async with self.sessions() as s:
            now = utcnow()
            takeover = and_(IndexingJob.status == "running", IndexingJob.lease_expires_at.is_not(None),
                            IndexingJob.lease_expires_at < now)
            result = await s.execute(
                update(IndexingJob)
                .where(IndexingJob.id == job_id, (IndexingJob.status == "queued") | takeover)
                .values(status="running", attempts=IndexingJob.attempts + 1, heartbeat_at=now,
                        started_at=func.coalesce(IndexingJob.started_at, now), lease_token=token,
                        lease_expires_at=lease_expiry(now), next_retry_at=None, error_message=None,
                        phase="starting", updated_at=now)
                .execution_options(synchronize_session=False)
            )
            await s.commit()
        if result.rowcount == 1:
            self.lease = token
            return True
        return False

    def _owned(self, job_id: uuid.UUID):
        return and_(IndexingJob.id == job_id, IndexingJob.status == "running", IndexingJob.lease_token == self.lease)

    async def _update_job(self, job_id: uuid.UUID, session=None, **values) -> None:
        """Update the job only while this worker holds its lease (renews the lease)."""
        now = utcnow()
        values.setdefault("heartbeat_at", now)
        values.setdefault("lease_expires_at", lease_expiry(now))
        values["updated_at"] = now
        statement = update(IndexingJob).where(self._owned(job_id)).values(**values) \
            .execution_options(synchronize_session=False)
        if session is not None:
            result = await session.execute(statement)
        else:
            async with self.sessions() as s:
                result = await s.execute(statement)
                await s.commit()
        if result.rowcount != 1:
            raise _LeaseLost()

    async def _release(self, job_id: uuid.UUID, repo_id: uuid.UUID, repo_status: Optional[str], **values) -> bool:
        """Final job state + repository status in one transaction, fenced by the lease."""
        now = utcnow()
        values.update(lease_token=None, lease_expires_at=None, heartbeat_at=now, updated_at=now)
        async with self.sessions() as s:
            async with s.begin():
                result = await s.execute(update(IndexingJob).where(self._owned(job_id)).values(**values)
                                         .execution_options(synchronize_session=False))
                if result.rowcount != 1:
                    return False
                if repo_status:
                    await s.execute(update(Repository).where(Repository.id == repo_id)
                                    .values(indexing_status=repo_status))
        return True

    # ---------------------------------------------------------------- entry point

    async def run(self, job_id: uuid.UUID) -> JobOutcome:
        job_id = uuid.UUID(str(job_id))
        if not await self._claim(job_id):
            logger.info("Indexing job %s is not claimable (running elsewhere or finished); skipping", job_id)
            return JobOutcome("skipped")

        async with self.sessions() as s:
            job = await s.get(IndexingJob, job_id)
            repo = await s.get(Repository, job.repository_id) if job else None
            installation = await s.get(GitHubInstallation, repo.installation_id) if repo else None
            if job is None or repo is None or installation is None:
                return JobOutcome("skipped", message="Repository no longer exists")
            context = {
                "repo_id": repo.id, "owner": repo.owner, "name": repo.name,
                "installation_id": installation.installation_id, "default_branch": repo.default_branch,
                "was_indexed": repo.is_indexed, "attempts": job.attempts, "force_full": job.force_full,
                "requested_ref": job.requested_ref, "commit_sha": job.commit_sha, "pinned_at": utcnow(),
                "started": time.perf_counter(), "trigger": job.trigger, "indexed_ref": repo.indexed_ref,
            }
            await s.execute(update(Repository).where(Repository.id == repo.id).values(indexing_status="indexing"))
            await s.commit()

        try:
            stats = await self._index(job_id, context)
        except _Superseded as exc:
            return await self._supersede(job_id, context, exc)
        except _LeaseLost:
            logger.warning("Indexing job %s lost its lease; another worker owns it now. Nothing was published.",
                           job_id)
            return JobOutcome("skipped", message="lease lost")
        except _Retryable as exc:
            return await self._retry_or_fail(job_id, context, str(exc), exc.delay)
        except RepositoryGoneError:
            logger.info("Repository of job %s was disconnected during indexing", job_id)
            return JobOutcome("skipped", message="Repository no longer exists")
        except _Fatal as exc:
            return await self._fail(job_id, context, str(exc))
        except Exception as exc:  # unexpected: record a safe message, keep details in logs
            logger.exception("Indexing job %s failed unexpectedly", job_id)
            return await self._fail(job_id, context, f"Unexpected error ({type(exc).__name__}). See worker logs.")
        logger.info("Indexing job %s succeeded (%s): %s", job_id, stats.get("mode"),
                    {k: stats.get(k) for k in ("files_parsed", "embeddings_generated", "embeddings_reused")})
        return JobOutcome("succeeded")

    def _previous_status(self, ctx) -> str:
        return "indexed" if ctx["was_indexed"] else "pending"

    async def _retry_or_fail(self, job_id, context, message: str, delay: float) -> JobOutcome:
        if context["attempts"] >= settings.INDEX_MAX_ATTEMPTS:
            return await self._fail(job_id, context, f"{message} (gave up after {context['attempts']} attempts)")
        delay = max(5.0, min(delay, 3600.0))
        released = await self._release(job_id, context["repo_id"], self._previous_status(context),
                                       status="queued", phase="waiting_retry", error_message=f"Retrying: {message}",
                                       next_retry_at=utcnow() + timedelta(seconds=delay))
        if not released:
            return JobOutcome("skipped", message="lease lost")
        logger.warning("Indexing job %s will retry in %.0fs: %s", job_id, delay, message)
        return JobOutcome("retry", retry_after=delay, message=message)

    async def _fail(self, job_id, context, message: str) -> JobOutcome:
        # A previously successful snapshot stays queryable.
        released = await self._release(
            job_id, context["repo_id"], "indexed" if context["was_indexed"] else "failed",
            status="failed", phase="failed", error_message=message[:2000], finished_at=utcnow(),
            duration_ms=int((time.perf_counter() - context["started"]) * 1000))
        if not released:
            return JobOutcome("skipped", message="lease lost")
        return JobOutcome("failed", message=message)

    async def _supersede(self, job_id, ctx, exc: _Superseded) -> JobOutcome:
        """Stop without publishing and queue one successor job for the newer target."""
        now = utcnow()
        async with self.sessions() as s:
            async with s.begin():
                repo = await lock_repository(s, ctx["repo_id"])
                result = await s.execute(update(IndexingJob).where(self._owned(job_id)).values(
                    status="superseded", mode="superseded", phase="superseded", finished_at=now,
                    lease_token=None, lease_expires_at=None, updated_at=now,
                    error_message=f"A newer commit ({exc.target_commit[:12]}) was requested; this run was not "
                                  "published and the newer commit is indexed instead.",
                    duration_ms=int((time.perf_counter() - ctx["started"]) * 1000),
                ).execution_options(synchronize_session=False))
                if result.rowcount != 1:
                    return JobOutcome("skipped", message="lease lost")
                successor = IndexingJob(
                    repository_id=repo.id, status="queued", trigger="push", force_full=ctx["force_full"],
                    requested_ref=exc.target_ref or ctx["requested_ref"], commit_sha=exc.target_commit,
                    base_commit_sha=repo.last_indexed_commit,
                )
                s.add(successor)
                await s.flush()
                await s.execute(update(IndexingJob).where(IndexingJob.id == job_id)
                                .values(superseded_by_id=successor.id))
                successor_id = successor.id
        logger.info("Indexing job %s superseded by %s (target %s)", job_id, successor_id, exc.target_commit[:12])
        try:
            task_id = self.dispatch(successor_id)
            async with self.sessions() as s:
                await s.execute(update(IndexingJob).where(IndexingJob.id == successor_id)
                                .values(celery_task_id=task_id))
                await s.commit()
        except IndexingDispatchError:
            # The successor stays queued; the next request or push retry re-sends it.
            logger.warning("Could not dispatch successor job %s; it stays queued", successor_id)
        return JobOutcome("superseded", successor_job_id=str(successor_id))

    async def _checkpoint(self, job_id: uuid.UUID, ctx: dict, pinned: str, **values) -> None:
        """Renew the lease and stop if a newer commit became the repository's target."""
        await self._update_job(job_id, **values)
        async with self.sessions() as s:
            row = (await s.execute(select(Repository.target_commit_sha, Repository.target_ref,
                                          Repository.target_requested_at)
                                   .where(Repository.id == ctx["repo_id"]))).first()
        if row is None:
            raise RepositoryGoneError("Repository no longer exists")
        if self._is_newer_target(row, ctx, pinned):
            raise _Superseded(row[0], row[1])

    @staticmethod
    def _is_newer_target(row, ctx, commit_sha: str) -> bool:
        target, _, requested_at = row
        requested_at = _aware(requested_at)
        return bool(target and target != commit_sha and requested_at and requested_at > ctx["pinned_at"])

    # ---------------------------------------------------------------- stages

    async def _index(self, job_id: uuid.UUID, ctx: dict) -> dict:
        inst, owner, name = ctx["installation_id"], ctx["owner"], ctx["name"]
        timings: Dict[str, int] = {}
        clock = time.perf_counter()

        def lap(label: str) -> None:
            nonlocal clock
            now = time.perf_counter()
            timings[label] = int((now - clock) * 1000)
            clock = now

        embedder = self.embedder_factory()
        if embedder is not None:
            async with self.sessions() as s:
                try:
                    await verify_embedding_dimensions(s, embedder.dimensions)
                except EmbeddingDimensionMismatchError as exc:
                    raise _Fatal(str(exc))

        # 1. Pin the commit.
        await self._update_job(job_id, phase="resolving", progress=1.0)
        commit_sha = ctx["commit_sha"]
        ref = ctx["requested_ref"]
        try:
            if not commit_sha:
                meta = await self.github.get_repository_metadata(inst, owner, name)
                # Unpinned runs follow the branch indexed last (default branch at first).
                ref = ref or ctx["indexed_ref"] or meta.get("default_branch") or ctx["default_branch"]
                await self._refresh_repository(ctx["repo_id"], meta)
                commit_sha = await self.github.resolve_commit_sha(inst, owner, name, ref)
                ctx["pinned_at"] = utcnow()
            ref = ref or ctx["default_branch"]
            ctx["ref"] = ref
            # 2. Discover files at that commit.
            await self._checkpoint(job_id, ctx, commit_sha, phase="discovering", commit_sha=commit_sha)
            discovery = await discover_files(self.github, inst, owner, name, commit_sha)
            lap("discovery_ms")

            # 3. Change set against the published snapshot.
            async with self.sessions() as s:
                base_commit = (await s.execute(select(Repository.last_indexed_commit)
                                               .where(Repository.id == ctx["repo_id"]))).scalar_one_or_none()
                stored = stored_from_rows(await load_snapshot_files(s, ctx["repo_id"]))
            target = [TargetFile(f.path, f.blob_sha, f.language, f.size) for f in discovery.files]
            changes = detect_changes(stored, target, base_commit=base_commit if stored else None,
                                     target_commit=commit_sha, force_full=ctx["force_full"],
                                     pipeline_version=INDEX_PIPELINE_VERSION)
            if changes.added and changes.deleted and base_commit:
                # Unpaired adds and deletes: ask GitHub for renames (with modifications).
                compare = await compare_renames(self.github, inst, owner, name, base_commit, commit_sha)
                changes = detect_changes(stored, target, base_commit=base_commit, target_commit=commit_sha,
                                         compare=compare, force_full=ctx["force_full"],
                                         pipeline_version=INDEX_PIPELINE_VERSION)
        except GitHubRateLimitError as exc:
            raise _Retryable(str(exc), exc.retry_after_seconds or 60.0)
        except GitHubNotFoundError as exc:
            raise _Fatal(f"GitHub could not find the repository or commit: {exc}")
        except GitHubServiceError as exc:
            if exc.status_code is None or exc.status_code >= 500:
                raise _Retryable(str(exc), 30.0 * ctx["attempts"])
            raise _Fatal(f"GitHub request failed: {exc}")
        except DiscoveryError as exc:
            raise _Fatal(str(exc))
        lap("change_detection_ms")

        skipped = Counter(discovery.skipped)
        by_path = {f.path: f for f in discovery.files}
        to_process = [by_path[p] for p in changes.to_process]
        moves = [FileMove(r.old_path, r.new_path) for r in changes.moves]
        await self._checkpoint(job_id, ctx, commit_sha, phase="processing", progress=PROGRESS_DISCOVERY,
                               files_total=len(discovery.files), files_changed=len(to_process) + len(moves))

        # 4. Fetch, screen, parse and chunk only what changed.
        upserts, excluded, failed_paths, fetch_stats = await self._process_files(job_id, ctx, commit_sha,
                                                                                 to_process, skipped)
        lap("processing_ms")
        if failed_paths:
            # Publishing the previous content of these files under the new commit would mix
            # commits. Retry first; on the last attempt they are excluded from the snapshot
            # (reported as failed) rather than kept stale.
            if ctx["attempts"] < settings.INDEX_MAX_ATTEMPTS:
                raise _Retryable(f"{len(failed_paths)} file(s) could not be downloaded", 30.0 * ctx["attempts"])
            for path in failed_paths:
                f = by_path[path]
                excluded.append(SkippedFile(path=f.path, blob_sha=f.blob_sha, language=f.language,
                                            size_bytes=f.size, reason=SkipReason.FETCH_FAILED.value))
        # Renamed files that were re-processed replace their old path.
        deleted = sorted(set(changes.deleted) | {r.old_path for r in changes.renamed if r not in changes.moves})

        # 5. Embeddings: changed chunks, moved chunks (their title holds the path), backfill.
        await self._checkpoint(job_id, ctx, commit_sha, phase="embedding", progress=PROGRESS_FILES_END)
        embed = await self._embed(job_id, ctx, embedder, upserts, changes, moves)
        lap("embedding_ms")

        is_noop = (changes.is_empty and base_commit == commit_sha and not embed["rekey"]
                   and not failed_paths and await self._graph_current(ctx["repo_id"], commit_sha))
        mode = ("noop" if is_noop else "initial" if not ctx["was_indexed"] or not stored
                else "full" if ctx["force_full"] else "incremental")
        stats = self._stats(discovery, changes, skipped, upserts, excluded, failed_paths, fetch_stats, embed,
                            mode, moves)

        # 6. Publish atomically (or record a genuine no-op).
        await self._checkpoint(job_id, ctx, commit_sha, phase="saving", progress=PROGRESS_EMBED_END)
        async with self.sessions() as s:
            async with s.begin():
                repo = await lock_repository(s, ctx["repo_id"])
                # Fencing: only the lease holder may publish ...
                owned = (await s.execute(select(IndexingJob.id).where(self._owned(job_id)))).first()
                if owned is None:
                    raise _LeaseLost()
                # ... never a commit older than the current target ...
                if self._is_newer_target((repo.target_commit_sha, repo.target_ref, repo.target_requested_at),
                                         ctx, commit_sha):
                    raise _Superseded(repo.target_commit_sha, repo.target_ref)
                # ... and only on top of the snapshot the change set was computed from.
                if repo.last_indexed_commit != base_commit:
                    raise _Retryable("The published snapshot changed while this job ran", 5.0)
                result = None
                if not is_noop:
                    if embed["rekey"]:
                        # Before apply_snapshot: it removes embeddings no chunk references.
                        await s.execute(update(CodeChunk), [{"id": chunk_id, "embedding_key": key}
                                                            for chunk_id, key in embed["rekey"].items()])
                    started = time.perf_counter()
                    result = await apply_snapshot(s, ctx["repo_id"], commit_sha, upserts, deleted, excluded,
                                                  moves=moves, indexed_ref=ref, index_version=INDEX_PIPELINE_VERSION)
                    timings["publish_ms"] = int((time.perf_counter() - started) * 1000)
                    stats.update(self._graph_stats(result))
                else:
                    stats.update({"graph_edges_created": 0, "graph_edges_updated": 0, "graph_mode": "unchanged",
                                  "graph_ms": 0})
                if repo.target_commit_sha and (repo.target_commit_sha == commit_sha or not self._is_newer_target(
                        (repo.target_commit_sha, repo.target_ref, repo.target_requested_at), ctx, commit_sha)):
                    repo.target_commit_sha = None  # satisfied (or older than what was just indexed)
                    repo.target_ref = None
                    repo.target_requested_at = None
                if is_noop:
                    repo.indexing_status = "indexed"
                duration = int((time.perf_counter() - ctx["started"]) * 1000)
                stats["timings"] = timings
                stats["duration_ms"] = duration
                await self._update_job(
                    job_id, session=s, status="succeeded", phase="done", progress=100.0, commit_sha=commit_sha,
                    mode=mode, files_indexed=result.files_total if result else repo.total_files,
                    files_skipped=sum(skipped.values()), files_failed=len(failed_paths),
                    files_deleted=result.files_deleted if result else 0,
                    chunks_total=result.chunks_total if result else repo.total_chunks,
                    embeddings_created=embed["created"], embeddings_reused=embed["reused"], stats=stats,
                    error_message=None, finished_at=utcnow(), duration_ms=duration, lease_token=None,
                    lease_expires_at=None,
                )
        return stats

    async def _graph_current(self, repo_id: uuid.UUID, commit_sha: str) -> bool:
        async with self.sessions() as s:
            repo = await s.get(Repository, repo_id)
            return bool(repo and repo.graph_commit_sha == commit_sha
                        and (repo.graph_stats or {}).get("resolver_version") == RESOLVER_VERSION)

    @staticmethod
    def _graph_stats(result) -> dict:
        graph = result.graph or {}
        return {
            "graph_mode": graph.get("mode", "unchanged"),
            "graph_edges_created": result.graph_rows_created,
            "graph_edges_updated": graph.get("rows_changed_this_build", 0),
            "graph_sites_resolved": graph.get("sites_resolved_this_build", 0),
            "graph_ms": graph.get("elapsed_ms", 0),
        }

    @staticmethod
    def _stats(discovery, changes: ChangeSet, skipped, upserts, excluded, failed_paths, fetch_stats, embed,
               mode, moves) -> dict:
        counts = changes.counts()
        files_parsed = len(upserts)
        return {
            "mode": mode,
            "files_total": len(discovery.files),
            "files_added": counts["added"],
            "files_modified": counts["modified"],
            "files_deleted": counts["deleted"],
            "files_renamed": counts["renamed"],
            "files_unchanged": counts["unchanged"],
            "files_reprocessed": counts["reprocess"],
            "files_moved_without_parsing": len(moves),
            "files_downloaded": fetch_stats["downloaded"],
            "files_parsed": files_parsed,
            "files_not_parsed": len(discovery.files) - files_parsed,
            "files_excluded_after_screening": len(excluded),
            "files_failed": len(failed_paths),
            "chunks_created": sum(len(d.chunks) for d in upserts),
            "chunks_reused": embed["chunks_reused"],
            "embeddings_generated": embed["created"],
            "embeddings_reused": embed["reused"],
            "embedding_api_calls": embed["api_calls"],
            "full_reconciliation": bool(changes.metadata.get("full_reconciliation")),
            "change_detection": changes.metadata,
            "renames": [{"from": r.old_path, "to": r.new_path, "identical": r.identical, "source": r.source}
                        for r in changes.renamed[:RENAMES_IN_STATS]],
            "base_commit": changes.base_commit,
            "target_commit": changes.target_commit,
            "skipped_by_reason": dict(skipped),
            "truncated_tree": discovery.used_truncation_fallback,
            "tree_requests": discovery.tree_requests,
            **embed["stats"],
        }

    async def _refresh_repository(self, repository_id: uuid.UUID, meta: dict) -> None:
        values = {}
        if isinstance(meta.get("default_branch"), str) and meta["default_branch"]:
            values["default_branch"] = meta["default_branch"][:255]
        if isinstance(meta.get("private"), bool):
            values["is_private"] = meta["private"]
        if values:
            async with self.sessions() as s:
                await s.execute(update(Repository).where(Repository.id == repository_id).values(**values))
                await s.commit()

    async def _process_files(self, job_id, ctx, commit_sha, changed: Sequence[DiscoveredFile], skipped: Counter
                             ) -> Tuple[List[FileIndexData], List[SkippedFile], List[str], dict]:
        semaphore = asyncio.Semaphore(max(1, settings.INDEX_FETCH_CONCURRENCY))
        results: List[Optional[FileIndexData]] = [None] * len(changed)
        excluded: List[SkippedFile] = []
        failed: List[str] = []
        fetch_stats = {"downloaded": 0}
        done = 0

        async def work(i, discovered):
            async with semaphore:
                loaded = await load_file(self.github, ctx["installation_id"], ctx["owner"], ctx["name"], discovered)
            if not loaded.included:
                return i, None, loaded.skip_reason
            parsed = parse_file(discovered.path, discovered.language, loaded.text)
            chunks = chunk_file(parsed, repository_id=ctx["repo_id"], commit_sha=commit_sha)
            return i, FileIndexData(
                path=discovered.path, blob_sha=discovered.blob_sha, language=discovered.language,
                size_bytes=discovered.size, parse=parsed.result, chunks=chunks,
                embedding_keys=[None] * len(chunks),
            ), None

        tasks = [asyncio.create_task(work(i, f)) for i, f in enumerate(changed)]
        try:
            for finished in asyncio.as_completed(tasks):
                i, data, reason = await finished
                if reason != SkipReason.FETCH_FAILED:
                    fetch_stats["downloaded"] += 1
                if data is not None:
                    results[i] = data
                elif reason == SkipReason.FETCH_FAILED:
                    failed.append(changed[i].path)
                else:
                    skipped[reason.value] += 1
                    f = changed[i]
                    excluded.append(SkippedFile(path=f.path, blob_sha=f.blob_sha, language=f.language,
                                                size_bytes=f.size, reason=reason.value))
                done += 1
                if done % 25 == 0 or done == len(changed):
                    progress = PROGRESS_DISCOVERY + (PROGRESS_FILES_END - PROGRESS_DISCOVERY) * done / max(1, len(changed))
                    await self._update_job(job_id, files_processed=done, progress=round(progress, 1))
        except GitHubRateLimitError as exc:
            raise _Retryable(str(exc), exc.retry_after_seconds or 60.0)
        finally:
            for t in tasks:
                if not t.done():
                    t.cancel()
        return [r for r in results if r is not None], excluded, failed, fetch_stats

    async def _chunk_embedding_state(self, repo_id, model: Optional[str], dims: Optional[int]) -> Dict[str, Tuple[int, int]]:
        """Per stored file path: (chunks, chunks whose vector matches the current configuration)."""
        async with self.sessions() as s:
            valid = exists().where(ChunkEmbedding.repository_id == CodeChunk.repository_id,
                                   ChunkEmbedding.embedding_key == CodeChunk.embedding_key,
                                   ChunkEmbedding.model == (model or ""), ChunkEmbedding.dimensions == (dims or 0))
            totals = dict((await s.execute(
                select(IndexedFile.file_path, func.count(CodeChunk.id))
                .join(CodeChunk, CodeChunk.file_id == IndexedFile.id)
                .where(IndexedFile.repository_id == repo_id).group_by(IndexedFile.file_path)
            )).all())
            valid_counts: Dict[str, int] = {}
            if model:
                valid_counts = dict((await s.execute(
                    select(IndexedFile.file_path, func.count(CodeChunk.id))
                    .join(CodeChunk, CodeChunk.file_id == IndexedFile.id)
                    .where(IndexedFile.repository_id == repo_id, valid).group_by(IndexedFile.file_path)
                )).all())
        return {p: (n, valid_counts.get(p, 0)) for p, n in totals.items()}

    async def _embed(self, job_id, ctx, embedder: Optional[GeminiEmbedder], upserts: Sequence[FileIndexData],
                     changes: ChangeSet, moves: Sequence[FileMove]) -> dict:
        model = embedder.model if embedder else None
        dims = embedder.dimensions if embedder else None
        state = await self._chunk_embedding_state(ctx["repo_id"], model, dims)
        unchanged = set(changes.unchanged)
        moved_from = {m.old_path: m.new_path for m in moves}
        chunks_reused = sum(state.get(p, (0, 0))[0] for p in unchanged | set(moved_from))
        carried = sum(state.get(p, (0, 0))[1] for p in unchanged)

        if embedder is None:
            return {"created": 0, "reused": 0, "rekey": {}, "chunks_reused": chunks_reused, "api_calls": 0,
                    "stats": {"embeddings": "skipped: GEMINI_API_KEY is not configured"}}

        inputs: Dict[str, EmbeddingInput] = {}
        for data in upserts:
            keys = []
            for chunk in data.chunks:
                item = chunk_input(chunk, model=model)
                key = item.key(model, dims)
                inputs.setdefault(key, item)
                keys.append(key)
            data.embedding_keys = keys

        # Stored chunks whose key must change: moved files (the path is part of the
        # embedded title) and unchanged files without a vector for this configuration.
        backfill_paths = {p for p in unchanged if state.get(p, (0, 0))[1] < state.get(p, (0, 0))[0]}
        rekey: Dict[uuid.UUID, str] = {}
        wanted = backfill_paths | set(moved_from)
        if wanted:
            async with self.sessions() as s:
                rows = (await s.execute(
                    select(CodeChunk.id, CodeChunk.content, CodeChunk.context, CodeChunk.qualified_name,
                           CodeChunk.embedding_key, IndexedFile.file_path)
                    .join(IndexedFile, IndexedFile.id == CodeChunk.file_id)
                    .where(CodeChunk.repository_id == ctx["repo_id"])
                )).all()
            for chunk_id, content, context, qualified, stored_key, path in rows:
                if path not in wanted:
                    continue
                item = document_input(content, title=chunk_title(moved_from.get(path, path), qualified),
                                      context=context, model=model)
                key = item.key(model, dims)
                if key != stored_key:
                    rekey[chunk_id] = key
                inputs.setdefault(key, item)
            carried -= sum(state.get(p, (0, 0))[1] for p in backfill_paths)

        async with self.sessions() as s:
            present = await existing_embedding_keys(s, ctx["repo_id"], inputs.keys(), model=model, dimensions=dims)
        missing = [inputs[k] for k in inputs if k not in present]
        created = 0

        async def persist(batch, vectors):
            nonlocal created
            async with self.sessions() as s:
                await save_embeddings(s, ctx["repo_id"], model, dims,
                                      [(item.key(model, dims), v) for item, v in zip(batch, vectors)])
                await s.commit()
            created += len(batch)
            progress = PROGRESS_FILES_END + (PROGRESS_EMBED_END - PROGRESS_FILES_END) * created / max(1, len(missing))
            await self._update_job(job_id, embeddings_created=created, progress=round(progress, 1))

        try:
            await embedder.embed(missing, on_batch=persist)
        except EmbeddingRateLimitError as exc:
            raise _Retryable(str(exc), exc.retry_after_seconds or 60.0)
        except EmbeddingUnavailableError as exc:
            raise _Retryable(str(exc), 60.0 * ctx["attempts"])
        except EmbeddingConfigurationError as exc:
            raise _Fatal(str(exc))
        except EmbeddingError as exc:
            raise _Fatal(f"Embedding failed: {exc}")

        calibration = embedder.stats.calibration
        return {
            "created": created,
            # Vectors kept without an API call: cache hits plus untouched unchanged chunks.
            "reused": (len(inputs) - len(missing)) + max(0, carried),
            "rekey": rekey,
            "chunks_reused": chunks_reused,
            "api_calls": embedder.stats.requests,
            "stats": {
                "embedding_model": model,
                "embedding_dimensions": dims,
                "embedding_requests": embedder.stats.requests,
                "embedding_cache_hits": len(inputs) - len(missing),
                "embeddings_backfilled_files": len(backfill_paths),
                "token_estimate_ratio": calibration.ratio,
                "api_prompt_tokens": calibration.actual or None,
            },
        }


def default_embedder() -> Optional[GeminiEmbedder]:
    """Embeddings are skipped (not failed) when no API key is configured."""
    return GeminiEmbedder() if settings.GEMINI_API_KEY else None
