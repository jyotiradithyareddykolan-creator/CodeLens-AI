"""Unified diff parsing (no external dependencies).

Two entry points:

* ``parse_patch``: the per-file ``patch`` text GitHub returns from the compare and
  pull-request-files APIs (hunks only, no file headers).
* ``parse_unified_diff``: a complete ``git diff`` (file headers, renames, binary
  markers, new/deleted files), used for fixtures and offline evaluation.

Line numbers: ``old_line`` refers to the base side (merge base of the comparison),
``new_line`` to the head side. A finding must say which side its lines refer to.
"""

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$")
_GIT_HEADER = re.compile(r'^diff --git (?:"?a/(.+?)"?) (?:"?b/(.+?)"?)$')


@dataclass
class DiffLine:
    kind: str  # "add", "del", "ctx"
    text: str
    old_line: Optional[int] = None
    new_line: Optional[int] = None


@dataclass
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    section: str = ""
    lines: List[DiffLine] = field(default_factory=list)
    hunk_id: str = ""  # "H1", "H2", ... assigned per analysis

    @property
    def added_lines(self) -> Set[int]:
        return {line.new_line for line in self.lines if line.kind == "add" and line.new_line is not None}

    @property
    def removed_lines(self) -> Set[int]:
        return {line.old_line for line in self.lines if line.kind == "del" and line.old_line is not None}

    def new_range(self) -> Optional[Tuple[int, int]]:
        numbers = [line.new_line for line in self.lines if line.new_line is not None]
        return (min(numbers), max(numbers)) if numbers else None

    def old_range(self) -> Optional[Tuple[int, int]]:
        numbers = [line.old_line for line in self.lines if line.old_line is not None]
        return (min(numbers), max(numbers)) if numbers else None

    def covers(self, side: str, start: int, end: int) -> bool:
        rng = self.new_range() if side == "head" else self.old_range()
        return rng is not None and rng[0] <= start <= end <= rng[1]

    def text_at(self, side: str, line_no: int) -> Optional[str]:
        for line in self.lines:
            if side == "head" and line.new_line == line_no:
                return line.text
            if side == "base" and line.old_line == line_no:
                return line.text
        return None

    def as_dict(self) -> Dict[str, object]:
        return {
            "id": self.hunk_id,
            "header": f"@@ -{self.old_start},{self.old_count} +{self.new_start},{self.new_count} @@",
            "section": self.section[:200],
            "lines": [{"kind": l.kind, "old": l.old_line, "new": l.new_line, "text": l.text} for l in self.lines],
        }


@dataclass
class FilePatch:
    path: str
    previous_path: Optional[str] = None
    status: str = "modified"  # added, modified, removed, renamed
    is_binary: bool = False
    hunks: List[Hunk] = field(default_factory=list)
    truncated: bool = False

    @property
    def additions(self) -> int:
        return sum(1 for h in self.hunks for l in h.lines if l.kind == "add")

    @property
    def deletions(self) -> int:
        return sum(1 for h in self.hunks for l in h.lines if l.kind == "del")


def parse_patch(patch: Optional[str], max_lines: Optional[int] = None) -> Tuple[List[Hunk], bool]:
    """Parse hunk-only patch text. Returns ``(hunks, truncated)``.

    Handles CRLF line endings, "\\ No newline at end of file" markers and context
    lines whose single leading space was stripped. Parsing stops (``truncated``)
    after ``max_lines`` diff lines; the hunk being read is kept, cut at that point.
    """
    hunks: List[Hunk] = []
    if not patch:
        return hunks, False
    current: Optional[Hunk] = None
    old_no = new_no = 0
    seen = 0
    raw_lines = patch.split("\n")
    if raw_lines and raw_lines[-1] == "":
        raw_lines.pop()
    for raw in raw_lines:
        line = raw[:-1] if raw.endswith("\r") else raw
        header = HUNK_HEADER.match(line)
        if header:
            old_no, new_no = int(header.group(1)), int(header.group(3))
            current = Hunk(
                old_start=old_no, old_count=int(header.group(2) if header.group(2) is not None else 1),
                new_start=new_no, new_count=int(header.group(4) if header.group(4) is not None else 1),
                section=header.group(5) or "",
            )
            hunks.append(current)
            continue
        if current is None or line.startswith("\\"):
            continue  # preamble, or "\ No newline at end of file"
        if max_lines is not None and seen >= max_lines:
            return hunks, True
        marker, text = (line[0], line[1:]) if line else (" ", "")
        if marker == "+":
            current.lines.append(DiffLine("add", text, None, new_no))
            new_no += 1
        elif marker == "-":
            current.lines.append(DiffLine("del", text, old_no, None))
            old_no += 1
        elif marker == " ":
            current.lines.append(DiffLine("ctx", text, old_no, new_no))
            old_no += 1
            new_no += 1
        else:
            continue  # not a diff line (e.g. a following file header)
        seen += 1
    return hunks, False


def parse_unified_diff(text: str, max_lines_per_file: Optional[int] = None) -> List[FilePatch]:
    """Parse a complete ``git diff`` into per-file patches."""
    files: List[FilePatch] = []
    current: Optional[FilePatch] = None
    body: List[str] = []

    def flush() -> None:
        if current is not None:
            current.hunks, current.truncated = parse_patch("\n".join(body), max_lines_per_file)
            files.append(current)

    for raw in text.replace("\r\n", "\n").split("\n"):
        git = _GIT_HEADER.match(raw)
        if git:
            flush()
            current = FilePatch(path=git.group(2), previous_path=None)
            if git.group(1) != git.group(2):
                current.previous_path = git.group(1)
                current.status = "renamed"
            body = []
            continue
        if current is None:
            continue
        if raw.startswith("new file mode"):
            current.status = "added"
        elif raw.startswith("deleted file mode"):
            current.status = "removed"
        elif raw.startswith("rename from "):
            current.previous_path, current.status = raw[len("rename from "):], "renamed"
        elif raw.startswith("rename to "):
            current.path = raw[len("rename to "):]
        elif raw.startswith("Binary files ") or raw.startswith("GIT binary patch"):
            current.is_binary = True
        elif raw.startswith("--- ") or raw.startswith("+++ ") or raw.startswith("index ") \
                or raw.startswith("similarity index") or raw.startswith("old mode") or raw.startswith("new mode"):
            if raw.startswith("+++ ") and raw[4:] != "/dev/null" and current.status != "removed":
                current.path = raw[4:].removeprefix("b/")
            continue
        else:
            body.append(raw)
    flush()
    return files


def assign_hunk_ids(hunks_by_file: List[List[Hunk]]) -> Dict[str, Hunk]:
    """Number hunks H1..Hn across the whole PR (stable order: file order, then position)."""
    index: Dict[str, Hunk] = {}
    counter = 0
    for hunks in hunks_by_file:
        for hunk in hunks:
            counter += 1
            hunk.hunk_id = f"H{counter}"
            index[hunk.hunk_id] = hunk
    return index
