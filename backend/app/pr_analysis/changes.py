"""Collect a PR's changes pinned to its base and head commits.

* ``compare base...head`` (both SHAs) is the source of truth: per-file status, patch,
  head blob SHA and the merge base the diff's "old" side refers to.
* GitHub returns at most 300 files from a comparison. Larger PRs are listed through
  the paginated pull-request-files endpoint; that endpoint follows the PR's *current*
  head, so the caller confirms the head did not move (``HeadMovedError``).
* Head file contents are fetched by blob SHA from the comparison; base contents at
  the merge-base commit SHA. Code from different commits is never mixed.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.core.config import settings
from app.indexing.file_filter import SkipReason, classify_content, classify_path
from app.indexing.secret_scanner import redact_secrets, scan_text
from app.pr_analysis.diff import Hunk, assign_hunk_ids, parse_patch
from app.pr_analysis.tests_map import is_test_path

logger = logging.getLogger(__name__)

COMPARE_FILE_CAP = 300
FETCH_CONCURRENCY = 8
MAX_STORED_HUNK_LINES = 400  # per file, for the report's diff viewer


class HeadMovedError(Exception):
    """The PR head changed while its files were being listed."""


@dataclass
class ChangedFile:
    path: str
    status: str  # added, modified, removed, renamed, copied, changed
    previous_path: Optional[str] = None
    additions: int = 0
    deletions: int = 0
    head_blob_sha: Optional[str] = None
    language: Optional[str] = None
    is_test: bool = False
    hunks: List[Hunk] = field(default_factory=list)
    patch_truncated: bool = False
    analyzed: bool = False
    skip_reason: Optional[str] = None
    head_text: Optional[str] = None  # raw head content (parsed locally; never stored or sent)
    base_text: Optional[str] = None  # raw merge-base content
    redact_all: bool = False  # e.g. a private key was added: hide every line
    changed_symbols: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def added_lines(self) -> set:
        return {n for h in self.hunks for n in h.added_lines}

    @property
    def removed_lines(self) -> set:
        return {n for h in self.hunks for n in h.removed_lines}

    def hunk_for(self, side: str, start: int, end: int) -> Optional[Hunk]:
        for hunk in self.hunks:
            if hunk.covers(side, start, end):
                return hunk
        return None

    def redacted_line(self, text: str) -> str:
        return "[REDACTED]" if self.redact_all else redact_secrets(text)

    def stored_hunks(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        budget = MAX_STORED_HUNK_LINES
        for hunk in self.hunks:
            if budget <= 0:
                break
            data = hunk.as_dict()
            lines = data["lines"][:budget]
            budget -= len(lines)
            for line in lines:
                line["text"] = self.redacted_line(str(line["text"]))[:500]
            data["lines"] = lines
            data["section"] = self.redacted_line(str(data["section"]))
            out.append(data)
        return out

    def head_snippet(self, start: int, end: int, max_lines: int = 12) -> Optional[str]:
        if self.head_text is None:
            return None
        lines = self.head_text.split("\n")[start - 1:min(end, start + max_lines - 1)]
        return "\n".join(self.redacted_line(l) for l in lines) or None

    def base_snippet(self, start: int, end: int, max_lines: int = 12) -> Optional[str]:
        if self.base_text is None:
            return None
        lines = self.base_text.split("\n")[start - 1:min(end, start + max_lines - 1)]
        return "\n".join(self.redacted_line(l) for l in lines) or None


@dataclass
class PRChanges:
    merge_base_sha: str
    files: List[ChangedFile]
    total_files: int
    files_truncated: bool = False  # more files than PR_ANALYSIS_MAX_FILES were changed
    listing_source: str = "compare"

    def hunk_index(self) -> Dict[str, tuple]:
        return {h.hunk_id: (f, h) for f in self.files for h in f.hunks}

    def file(self, path: str) -> Optional[ChangedFile]:
        for f in self.files:
            if f.path == path:
                return f
        return None


def _decode(data: Optional[bytes]) -> Optional[str]:
    if data is None:
        return None
    result = classify_content(data)
    # SkipReason is a str enum, so test for it explicitly.
    return None if isinstance(result, SkipReason) else result


def classify_file(entry: Dict[str, Any], analyzed_so_far: int) -> ChangedFile:
    path = str(entry.get("filename") or "")
    status = str(entry.get("status") or "modified")
    changed = ChangedFile(
        path=path, status=status, previous_path=entry.get("previous_filename"),
        additions=int(entry.get("additions") or 0), deletions=int(entry.get("deletions") or 0),
        head_blob_sha=entry.get("sha") if status != "removed" else None, is_test=is_test_path(path),
    )
    decision = classify_path(path)
    changed.language = decision.language
    if decision.skip_reason is SkipReason.SENSITIVE_FILENAME:
        changed.skip_reason, changed.redact_all = "sensitive_filename", True
        return changed  # never parse or store its content
    patch = entry.get("patch")
    changed.hunks, changed.patch_truncated = parse_patch(patch, settings.PR_ANALYSIS_MAX_PATCH_LINES)
    if decision.skip_reason is not None:
        changed.skip_reason = decision.skip_reason.value
    elif not patch:
        changed.skip_reason = "no_patch" if status != "renamed" or changed.additions or changed.deletions \
            else "renamed_only"
    elif analyzed_so_far >= settings.PR_ANALYSIS_MAX_FILES:
        changed.skip_reason, changed.hunks = "file_limit", []
    else:
        changed.analyzed = True
    if changed.patch_truncated and changed.analyzed:
        changed.skip_reason = "patch_truncated"  # analysed, but only the first part of the diff
    return changed


async def collect_changes(github, installation_id: int, owner: str, repo: str, pr_number: int,
                          base_sha: str, head_sha: str) -> PRChanges:
    comparison = await github.compare_commits(installation_id, owner, repo, base_sha, head_sha)
    merge_base = str((comparison.get("merge_base_commit") or {}).get("sha") or base_sha)
    entries: List[Dict[str, Any]] = [e for e in (comparison.get("files") or []) if isinstance(e, dict)]
    source = "compare"
    if len(entries) >= COMPARE_FILE_CAP:
        listed = await github.list_pull_request_files(installation_id, owner, repo, pr_number)
        current = await github.get_pull_request(installation_id, owner, repo, pr_number)
        if str((current.get("head") or {}).get("sha") or "") != head_sha:
            raise HeadMovedError("The pull request head moved while its files were listed.")
        entries, source = [e for e in listed if isinstance(e, dict)], "pull_request_files"

    files: List[ChangedFile] = []
    analyzed = 0
    for entry in entries:
        changed = classify_file(entry, analyzed)
        analyzed += 1 if changed.analyzed else 0
        files.append(changed)
    assign_hunk_ids([f.hunks for f in files])

    semaphore = asyncio.Semaphore(FETCH_CONCURRENCY)

    async def load(changed: ChangedFile) -> None:
        async with semaphore:
            if changed.status != "removed" and changed.head_blob_sha:
                text = _decode(await github.get_blob(installation_id, owner, repo, changed.head_blob_sha))
                if text is None:
                    changed.analyzed, changed.skip_reason = False, "binary_or_generated"
                    return
                changed.head_text = text
            if changed.status in ("modified", "renamed", "removed", "changed", "copied"):
                base_path = changed.previous_path or changed.path
                changed.base_text = _decode(await github.get_file_bytes_at_commit(
                    installation_id, owner, repo, base_path, merge_base))
            if changed.head_text and any(f.rule_id == "private_key" for f in scan_text(changed.head_text)
                                         if f.line in changed.added_lines):
                changed.redact_all = True

    await asyncio.gather(*(load(f) for f in files if f.analyzed))
    return PRChanges(merge_base_sha=merge_base, files=files, total_files=len(entries),
                     files_truncated=analyzed >= settings.PR_ANALYSIS_MAX_FILES and any(
                         f.skip_reason == "file_limit" for f in files), listing_source=source)
