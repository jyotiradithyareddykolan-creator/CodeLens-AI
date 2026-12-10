"""Validation and deduplication of findings.

AI reviewer findings are accepted only when they are anchored in the actual diff:

* the file is one of the PR's changed files;
* at least one evidence id names a diff hunk (``H#``) of that file; every other id
  must exist (``H#`` hunks or ``S#`` repository context sources), invented ids reject;
* the lines lie inside a cited hunk on the stated side and touch a line the PR
  added (head) or removed (base); a finding about unchanged code is out of scope;
* "confirmed_issue" additionally requires ``quoted_code`` that matches the real
  source lines at that location. Otherwise the finding is downgraded to a
  "potential_risk" with low confidence.

Text is passed through the Phase 4 secret redaction and link sanitizer.
"""

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from app.core.config import settings
from app.indexing.secret_scanner import redact_secrets
from app.pr_analysis.changes import ChangedFile, PRChanges
from app.pr_analysis.schemas import (
    CONFIDENCE_ORDER,
    KIND_ORDER,
    SEVERITY_ORDER,
    ContextReference,
    FindingDraft,
    FindingLocation,
    ReviewerFinding,
)
from app.rag.context import AssembledContext
from app.rag.generation import sanitize_links

_ID = re.compile(r"^\s*\[?\s*([HS])(\d{1,4})\s*\]?\s*$", re.IGNORECASE)
SNAP_MAX_LINES = 15


@dataclass
class Rejection:
    reviewer: str
    reason: str
    file_path: str
    title: str

    def as_dict(self) -> Dict[str, str]:
        return {"reviewer": self.reviewer, "reason": self.reason, "file_path": self.file_path[:200],
                "title": self.title[:120]}


@dataclass
class ValidationResult:
    accepted: List[FindingDraft] = field(default_factory=list)
    rejected: List[Rejection] = field(default_factory=list)
    downgraded: int = 0


def _clean(text: Optional[str], limit: int) -> str:
    return redact_secrets(sanitize_links((text or "").strip()))[:limit]


def _normalize_code(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def quote_matches(file: ChangedFile, side: str, start: int, end: int, quote: Optional[str]) -> bool:
    """True if ``quote`` appears in the real source lines ``start..end`` (whitespace-insensitive)."""
    if not quote or not quote.strip():
        return False
    text = file.head_text if side == "head" else file.base_text
    if text is None:
        return False
    lines = text.split("\n")
    window = _normalize_code("\n".join(lines[max(0, start - 1):min(len(lines), end)]))
    wanted = _normalize_code(quote)
    return len(wanted) >= 4 and wanted in window


def _line_count(file: ChangedFile, side: str) -> int:
    text = file.head_text if side == "head" else file.base_text
    return len(text.split("\n")) if text is not None else 0


def validate_reviewer_findings(raw: Sequence[ReviewerFinding], changes: PRChanges, allowed: Set[str],
                               reviewer: str, context: Optional[AssembledContext] = None,
                               head_sha: Optional[str] = None) -> ValidationResult:
    result = ValidationResult()
    hunks = changes.hunk_index()
    sources = context.by_id() if context is not None else {}

    def reject(item: ReviewerFinding, reason: str) -> None:
        result.rejected.append(Rejection(reviewer, reason, item.file_path, item.title))

    for item in raw:
        if item.category not in allowed:
            reject(item, "category_not_allowed")
            continue
        file = changes.file(item.file_path)
        if file is None or not file.analyzed or file.redact_all:
            reject(item, "file_not_in_diff")
            continue
        side = item.side if item.side in ("head", "base") else "head"
        cited_hunks: List = []
        context_refs: List[ContextReference] = []
        invalid = False
        for raw_id in item.evidence_ids[:12]:
            match = _ID.match(str(raw_id))
            if not match:
                invalid = True
                break
            kind, number = match.group(1).upper(), match.group(2)
            ident = f"{kind}{int(number)}"
            if kind == "H":
                entry = hunks.get(ident)
                if entry is None:
                    invalid = True
                    break
                if entry[0].path == file.path:
                    cited_hunks.append(entry[1])
            else:
                source = sources.get(ident)
                if source is None:
                    invalid = True
                    break
                context_refs.append(ContextReference(source_id=ident, file_path=source.file_path,
                                                     start_line=source.start_line, end_line=source.end_line,
                                                     commit_sha=source.commit_sha))
        if invalid:
            reject(item, "unknown_evidence_id")
            continue
        if not cited_hunks:
            reject(item, "no_diff_evidence")
            continue

        start, end = item.start_line, max(item.start_line, item.end_line)
        hunk = next((h for h in cited_hunks if start >= 1 and h.covers(side, start, end)), None)
        if hunk is None:
            # Snap to the cited hunk's changed lines when the hunk is small.
            candidate = cited_hunks[0]
            changed = sorted(candidate.added_lines if side == "head" else candidate.removed_lines)
            if changed and changed[-1] - changed[0] + 1 <= SNAP_MAX_LINES:
                start, end, hunk = changed[0], changed[-1], candidate
            else:
                reject(item, "lines_outside_cited_hunk")
                continue
        if end > _line_count(file, side):
            reject(item, "line_out_of_range")
            continue
        changed_lines = hunk.added_lines if side == "head" else hunk.removed_lines
        if not any(start <= n <= end for n in changed_lines):
            reject(item, "not_changed_code")
            continue

        severity = item.severity if item.severity in SEVERITY_ORDER else "medium"
        kind = item.kind if item.kind in KIND_ORDER else "potential_risk"
        verified = quote_matches(file, side, start, end, item.quoted_code)
        if kind == "confirmed_issue" and not verified:
            kind = "potential_risk"
            result.downgraded += 1
        title = _clean(item.title, 200)
        explanation = _clean(item.explanation, 4000)
        if len(title) < 3 or not explanation:
            reject(item, "empty_text")
            continue
        snippet = file.head_snippet(start, end) if side == "head" else file.base_snippet(start, end)
        try:
            draft = FindingDraft(
                category=item.category, severity=severity, kind=kind, title=title, explanation=explanation,
                suggestion=_clean(item.suggestion, 2000) or None,
                location=FindingLocation(file_path=file.path, side=side, start_line=start, end_line=end,
                                         hunk_id=hunk.hunk_id),
                evidence_ids=[hunk.hunk_id] + [r.source_id for r in context_refs],
                source="llm", confidence_label="medium" if verified else "low", snippet=snippet,
                context_refs=context_refs,
            )
        except ValueError:
            reject(item, "schema")
            continue
        result.accepted.append(draft)
    return result


def _overlaps(a: FindingDraft, b: FindingDraft) -> bool:
    la, lb = a.location, b.location
    return (a.category == b.category and la.file_path == lb.file_path and la.side == lb.side
            and la.start_line <= lb.end_line and lb.start_line <= la.end_line)


_SECURITY_TERMS = re.compile(
    r"injection|inject|shell=true|arbitrary (command|code)|command execution|remote code|xss|cross-site|"
    r"path traversal|directory traversal|ssrf|deserializ|hard-?coded (secret|credential|password|key)|"
    r"authenticat|authoriz|privilege|csrf|open redirect",
    re.IGNORECASE,
)


def _misfiled_security(existing: FindingDraft, finding: FindingDraft) -> Optional[Tuple[FindingDraft, FindingDraft]]:
    """``(security_finding, misfiled)`` when an AI finding of another category describes a
    security problem on the same lines as a security finding, else ``None``.

    Reviewers sometimes report e.g. command injection as a bug as well; the report
    should show it once, under security.
    """
    for security, other in ((existing, finding), (finding, existing)):
        if security.category != "security" or other.category == "security" or other.source != "llm":
            continue
        a, b = security.location, other.location
        if (a.file_path == b.file_path and a.side == b.side
                and a.start_line <= b.end_line and b.start_line <= a.end_line
                and _SECURITY_TERMS.search(f"{other.title}\n{other.explanation}")):
            return security, other
    return None


def _merge(primary: FindingDraft, other: FindingDraft) -> FindingDraft:
    sources = {primary.source, other.source}
    merged = primary.model_copy(deep=True)
    if SEVERITY_ORDER[other.severity] < SEVERITY_ORDER[merged.severity]:
        merged.severity = other.severity
    if KIND_ORDER[other.kind] < KIND_ORDER[merged.kind]:
        merged.kind = other.kind
    if "static_rule" in sources and "llm" in sources or "static_rule+llm" in sources:
        merged.source = "static_rule+llm"
        merged.confidence_label = "high"
    elif CONFIDENCE_ORDER[other.confidence_label] < CONFIDENCE_ORDER[merged.confidence_label]:
        merged.confidence_label = other.confidence_label
    if other.source == "llm" and primary.source != "llm" and other.explanation not in merged.explanation:
        merged.explanation = (merged.explanation + "\n\nAI reviewer: " + other.explanation)[:4000]
    merged.evidence_ids = list(dict.fromkeys(merged.evidence_ids + other.evidence_ids))
    seen = {r.source_id for r in merged.context_refs}
    merged.context_refs += [r for r in other.context_refs if r.source_id not in seen]
    merged.rule_id = merged.rule_id or other.rule_id
    return merged


def deduplicate(findings: Sequence[FindingDraft]) -> List[FindingDraft]:
    """Merge overlapping findings of the same category and drop exact duplicates.

    An AI finding filed under another category that describes a security problem on
    the lines of a security finding is folded into that security finding.

    Deterministic findings are processed first so they stay the primary record.
    """
    ordered = sorted(findings, key=lambda f: (f.source != "static_rule", f.sort_key()))
    kept: List[FindingDraft] = []
    for finding in ordered:
        for index, existing in enumerate(kept):
            if existing.fingerprint() == finding.fingerprint() or (
                    _overlaps(existing, finding) and (existing.rule_id is None or finding.rule_id is None
                                                      or existing.rule_id == finding.rule_id)):
                kept[index] = _merge(existing, finding)
                break
            pair = _misfiled_security(existing, finding)
            if pair is not None:
                kept[index] = _merge(*pair)
                break
        else:
            kept.append(finding)
    unique: Dict[str, FindingDraft] = {}
    for finding in kept:
        unique.setdefault(finding.fingerprint(), finding)
    return sorted(unique.values(), key=lambda f: f.sort_key())


def apply_limits(findings: Sequence[FindingDraft]) -> Tuple[List[FindingDraft], int]:
    """Keep the most important findings within the per-file and total limits."""
    per_file: Dict[str, int] = {}
    kept: List[FindingDraft] = []
    dropped = 0
    for finding in sorted(findings, key=lambda f: f.sort_key()):
        count = per_file.get(finding.location.file_path, 0)
        if count >= settings.PR_ANALYSIS_MAX_FINDINGS_PER_FILE or len(kept) >= settings.PR_ANALYSIS_MAX_FINDINGS:
            dropped += 1
            continue
        per_file[finding.location.file_path] = count + 1
        kept.append(finding)
    return kept, dropped
