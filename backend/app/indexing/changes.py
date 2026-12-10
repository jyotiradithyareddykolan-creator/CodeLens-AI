"""Change detection between the published snapshot and a target commit (Phase 7).

The authoritative comparison is a *tree diff by Git blob SHA*: the stored snapshot
(``indexed_files``: path -> blob SHA) against the complete tree listing at the target
commit. A blob SHA is the hash of the file content, so an unchanged blob SHA proves an
unchanged file without downloading it, whatever happened in between (several commits,
a branch switch, a force-push). This makes every run a reconciliation against the
published snapshot; commit history is never trusted to say what is *in* the snapshot.

History is used only to *pair renames*. GitHub's compare API (``base...head``) reports
``renamed`` files with their previous name, including renames with modifications. When
the base commit is missing (force-push, rewritten or unrelated history) or the
comparison fails, renames are paired by identical blob SHA only, and the change set
records why (``metadata``). A failed request is never treated as "no changes".

The result is a deterministic, JSON-serialisable :class:`ChangeSet`.
"""

import logging
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from app.services.github_service import (
    GitHubNotFoundError,
    GitHubRateLimitError,
    GitHubService,
    GitHubServiceError,
    is_git_sha,
)

logger = logging.getLogger(__name__)

# Bump when parsing or chunking output changes for the same input, so stored files are
# re-processed (``indexed_files.index_version``). Rows written before Phase 7 have NULL,
# which counts as version 1 (the output of Phases 3-6).
INDEX_PIPELINE_VERSION = 1

# GitHub's compare API lists at most 300 changed files.
COMPARE_FILE_LIMIT = 300


@dataclass(frozen=True)
class StoredFile:
    """One file of the published snapshot."""

    path: str
    blob_sha: str
    language: str
    excluded: bool = False  # skipped after content screening (no chunks)
    index_version: int = 1


@dataclass(frozen=True)
class TargetFile:
    """One indexable file at the target commit (from discovery: metadata only)."""

    path: str
    blob_sha: str
    language: str
    size: int = 0


@dataclass(frozen=True)
class Rename:
    old_path: str
    new_path: str
    old_blob_sha: str
    new_blob_sha: str
    source: str  # "blob" (identical content) | "compare" (GitHub rename detection)

    @property
    def identical(self) -> bool:
        return self.old_blob_sha == self.new_blob_sha


@dataclass
class ChangeSet:
    base_commit: Optional[str]
    target_commit: str
    added: List[str] = field(default_factory=list)
    modified: List[str] = field(default_factory=list)
    deleted: List[str] = field(default_factory=list)
    renamed: List[Rename] = field(default_factory=list)
    unchanged: List[str] = field(default_factory=list)
    # Unchanged blobs that must still be re-processed (pipeline version, forced rebuild).
    reprocess: List[str] = field(default_factory=list)
    metadata: Dict[str, object] = field(default_factory=dict)

    # ------------------------------------------------------------ derived views

    @property
    def moves(self) -> List[Rename]:
        """Renames whose stored rows can be moved without downloading or parsing."""
        reprocess = set(self.reprocess)
        return [r for r in self.renamed if r.identical and r.new_path not in reprocess]

    @property
    def to_process(self) -> List[str]:
        """Paths at the target commit whose content must be downloaded and parsed."""
        moved = {r.new_path for r in self.moves}
        paths = set(self.added) | set(self.modified) | set(self.reprocess)
        paths |= {r.new_path for r in self.renamed if r.new_path not in moved}
        return sorted(paths)

    @property
    def is_empty(self) -> bool:
        return not (self.added or self.modified or self.deleted or self.renamed or self.reprocess)

    def counts(self) -> Dict[str, int]:
        return {
            "added": len(self.added), "modified": len(self.modified), "deleted": len(self.deleted),
            "renamed": len(self.renamed), "unchanged": len(self.unchanged), "reprocess": len(self.reprocess),
        }

    def to_dict(self) -> dict:
        data = asdict(self)
        data["renamed"] = [asdict(r) for r in self.renamed]
        return data


@dataclass
class CompareResult:
    """Rename pairs reported by GitHub between two commits."""

    renames: List[Tuple[str, str]]
    status: str  # ok | partial | base_missing | unavailable | skipped | same_commit
    detail: Optional[str] = None


def detect_changes(
    stored: Iterable[StoredFile],
    target: Iterable[TargetFile],
    *,
    base_commit: Optional[str],
    target_commit: str,
    compare: Optional[CompareResult] = None,
    force_full: bool = False,
    pipeline_version: int = INDEX_PIPELINE_VERSION,
) -> ChangeSet:
    """Classify every path. Pure and deterministic (output lists are sorted)."""
    old: Dict[str, StoredFile] = {f.path: f for f in stored}
    new: Dict[str, TargetFile] = {f.path: f for f in target}

    added = sorted(p for p in new if p not in old)
    deleted = sorted(p for p in old if p not in new)
    common = sorted(p for p in new if p in old)
    modified = [p for p in common if old[p].blob_sha != new[p].blob_sha]
    unchanged = [p for p in common if old[p].blob_sha == new[p].blob_sha]

    # ---- rename pairing (only between a deleted and an added path of the same language)
    renames: List[Rename] = []
    added_left, deleted_left = set(added), set(deleted)

    def pair(old_path: str, new_path: str, source: str) -> None:
        o, n = old[old_path], new[new_path]
        if o.language != n.language or o.excluded:
            return  # different semantics (or no stored rows to reuse): delete + add
        renames.append(Rename(old_path, new_path, o.blob_sha, n.blob_sha, source))
        added_left.discard(new_path)
        deleted_left.discard(old_path)

    for old_path, new_path in sorted((compare.renames if compare else [])):
        if old_path in deleted_left and new_path in added_left:
            pair(old_path, new_path, "compare")

    # Identical content under a new path: pair deterministically by blob SHA.
    by_blob_deleted: Dict[str, List[str]] = defaultdict(list)
    by_blob_added: Dict[str, List[str]] = defaultdict(list)
    for p in sorted(deleted_left):
        by_blob_deleted[old[p].blob_sha].append(p)
    for p in sorted(added_left):
        by_blob_added[new[p].blob_sha].append(p)
    for blob, olds in sorted(by_blob_deleted.items()):
        for old_path, new_path in zip(olds, by_blob_added.get(blob, [])):
            if old_path in deleted_left and new_path in added_left:
                pair(old_path, new_path, "blob")

    reprocess: List[str] = []
    if force_full:
        reprocess = sorted(unchanged)
        reprocess += sorted(r.new_path for r in renames if r.identical)
    else:
        reprocess = sorted(p for p in unchanged if old[p].index_version < pipeline_version and not old[p].excluded)
        reprocess += sorted(r.new_path for r in renames
                            if r.identical and old[r.old_path].index_version < pipeline_version)
    unchanged = [p for p in unchanged if p not in set(reprocess)]

    metadata: Dict[str, object] = {
        "strategy": "tree_diff",
        "full_reconciliation": force_full or base_commit is None,
        "rename_detection": compare.status if compare else "blob_only",
    }
    if compare and compare.detail:
        metadata["rename_detection_detail"] = compare.detail
    if force_full:
        metadata["reason"] = "full rebuild requested"
    elif base_commit is None:
        metadata["reason"] = "no previous snapshot"
    elif compare and compare.status == "base_missing":
        metadata["full_reconciliation"] = True
        metadata["reason"] = "previous commit is not in the history (force-push or branch switch)"
    return ChangeSet(
        base_commit=base_commit, target_commit=target_commit, added=sorted(added_left),
        modified=modified, deleted=sorted(deleted_left), renamed=sorted(renames, key=lambda r: r.new_path),
        unchanged=unchanged, reprocess=sorted(set(reprocess)), metadata=metadata,
    )


async def compare_renames(
    github: GitHubService, installation_id: int, owner: str, repo: str,
    base_commit: Optional[str], target_commit: str,
) -> CompareResult:
    """Rename pairs from GitHub between the published and the target commit.

    Never raises for missing or unreachable history: the tree diff stays authoritative
    and renames fall back to blob identity. Rate limits propagate (the job retries).
    """
    if not base_commit or not is_git_sha(base_commit):
        return CompareResult([], "skipped", "no previous snapshot")
    if base_commit == target_commit:
        return CompareResult([], "same_commit")
    try:
        data = await github.compare_commits(installation_id, owner, repo, base_commit, target_commit)
    except GitHubRateLimitError:
        raise
    except GitHubNotFoundError:
        return CompareResult([], "base_missing", "the previous commit is no longer reachable")
    except GitHubServiceError as exc:
        logger.info("Compare %s...%s unavailable: %s", base_commit[:12], target_commit[:12], exc)
        return CompareResult([], "unavailable", "GitHub comparison failed")
    files = data.get("files") if isinstance(data.get("files"), list) else []
    renames = sorted(
        (f["previous_filename"], f["filename"]) for f in files
        if isinstance(f, dict) and f.get("status") == "renamed"
        and isinstance(f.get("previous_filename"), str) and isinstance(f.get("filename"), str)
    )
    status = "ok"
    detail = None
    if data.get("status") == "diverged":
        detail = "the target is not a descendant of the previous commit (force-push or branch switch)"
    if len(files) >= COMPARE_FILE_LIMIT:
        status = "partial"
        detail = f"GitHub lists at most {COMPARE_FILE_LIMIT} changed files; other renames are paired by content"
    return CompareResult(renames, status, detail)


def stored_from_rows(rows: Sequence[tuple]) -> List[StoredFile]:
    """``(path, blob, language, skip_reason, index_version)`` rows -> StoredFile."""
    return [StoredFile(path=p, blob_sha=b, language=lang, excluded=skip is not None, index_version=v or 1)
            for p, b, lang, skip, v in rows]
