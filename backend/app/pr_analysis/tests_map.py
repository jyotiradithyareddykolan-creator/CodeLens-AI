"""Test-file detection and missing-test analysis based on actual test files.

A changed symbol is only reported as lacking tests after looking at real test files:
test files changed in the PR (head versions) and test files in the repository index.
Without an index nothing is claimed (the analysis records "not checked").
"""

import re
import uuid
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CodeChunk, IndexedFile

TEST_DIRECTORIES = frozenset({"tests", "test", "__tests__", "spec", "specs", "testing"})
_JS_TEST = re.compile(r"\.(test|spec)\.(js|jsx|ts|tsx|mjs|cjs|mts|cts)$")
MAX_TEST_CHUNKS = 5000
MAX_SYMBOLS_CHECKED = 40


def is_test_path(path: str) -> bool:
    pure = PurePosixPath(path)
    name = pure.name.lower()
    if name == "conftest.py" or (name.startswith("test_") and name.endswith(".py")) or name.endswith("_test.py"):
        return True
    if _JS_TEST.search(name):
        return True
    return any(part.lower() in TEST_DIRECTORIES for part in pure.parts[:-1])


def conventional_test_names(path: str) -> List[str]:
    """File names a test for ``path`` conventionally has (``svc.py`` -> ``test_svc.py``)."""
    pure = PurePosixPath(path)
    stem, suffix = pure.stem, pure.suffix
    if suffix == ".py":
        return [f"test_{stem}.py", f"{stem}_test.py"]
    if suffix in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts"):
        return [f"{stem}.{kind}{ext}" for kind in ("test", "spec") for ext in (".js", ".jsx", ".ts", ".tsx")]
    return []


def _word(name: str) -> "re.Pattern[str]":
    return re.compile(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])")


def _module_name(path: str) -> str:
    """Name a test would use to import ``path`` (its stem, or the package for ``__init__``/``index``)."""
    pure = PurePosixPath(path)
    if pure.stem in ("__init__", "index") and pure.parent.name:
        return pure.parent.name
    return pure.stem


@dataclass
class TestIndex:
    """Test files known for this analysis (PR head versions take precedence)."""

    available: bool
    files: Dict[str, str] = field(default_factory=dict)  # path -> text (chunk text for indexed files)
    truncated: bool = False

    @property
    def paths(self) -> List[str]:
        return sorted(self.files)

    def references(self, name: str, limit: int = 5) -> List[Tuple[str, int]]:
        pattern = _word(name)
        found: List[Tuple[str, int]] = []
        for path in self.paths:
            text = self.files[path]
            match = pattern.search(text)
            if match:
                found.append((path, text.count("\n", 0, match.start()) + 1))
                if len(found) >= limit:
                    break
        return found


async def load_test_index(db: AsyncSession, repository_id: uuid.UUID, indexed: bool,
                          pr_test_files: Dict[str, str], removed_paths: Iterable[str]) -> TestIndex:
    """Indexed test files (chunk text concatenated) overlaid with the PR's head versions."""
    removed = set(removed_paths)
    files: Dict[str, str] = {}
    truncated = False
    if indexed:
        rows = (await db.execute(
            select(IndexedFile.file_path, CodeChunk.start_line, CodeChunk.content)
            .join(CodeChunk, CodeChunk.file_id == IndexedFile.id)
            .where(IndexedFile.repository_id == repository_id)
            .order_by(IndexedFile.file_path, CodeChunk.start_line)
        )).all()
        parts: Dict[str, List[str]] = {}
        count = 0
        for path, _start, content in rows:
            if not is_test_path(path) or path in removed:
                continue
            count += 1
            if count > MAX_TEST_CHUNKS:
                truncated = True
                break
            parts.setdefault(path, []).append(content)
        files = {path: "\n".join(chunks) for path, chunks in parts.items()}
    files.update(pr_test_files)
    return TestIndex(available=indexed or bool(pr_test_files), files=files, truncated=truncated)


@dataclass
class MissingTestResult:
    symbol: str
    file_path: str
    start_line: int
    end_line: int
    change: str
    covered_by_pr: List[str]
    existing_references: List[Tuple[str, int]]
    conventional_test_files: List[str]


def missing_tests(changed: Sequence[Tuple[str, Dict[str, object]]], test_index: TestIndex,
                  pr_test_paths: Sequence[str]) -> List[MissingTestResult]:
    """For each changed public symbol in non-test code, check real test files.

    Returns only symbols *not* referenced by any test file changed in this PR.
    ``changed`` holds ``(file_path, changed_symbol_dict)`` pairs.
    """
    results: List[MissingTestResult] = []
    pr_paths = set(pr_test_paths)
    checked = 0
    for file_path, symbol in changed:
        if checked >= MAX_SYMBOLS_CHECKED:
            break
        name = str(symbol.get("name") or "")
        if (symbol.get("change") == "removed" or symbol.get("kind") not in ("function", "method", "class")
                or not symbol.get("is_public") or is_test_path(file_path)):
            continue
        checked += 1
        short = name.split(".")[-1]
        refs = test_index.references(short, limit=10)
        covered = [path for path, _ in refs if path in pr_paths]
        if covered:
            continue
        if symbol.get("change") == "added":
            # A newly added symbol cannot already be tested by an unchanged test file;
            # a match there is the same word used for something else unless that test
            # also names the changed module (e.g. a function added to a tested module).
            module = _module_name(file_path)
            refs = [(path, line) for path, line in refs
                    if module and _word(module).search(test_index.files.get(path, ""))]
        conventional = [p for p in test_index.paths if PurePosixPath(p).name in conventional_test_names(file_path)]
        results.append(MissingTestResult(
            symbol=name, file_path=file_path, start_line=int(symbol["start_line"]), end_line=int(symbol["end_line"]),
            change=str(symbol.get("change")), covered_by_pr=[], existing_references=refs[:5],
            conventional_test_files=conventional[:3],
        ))
    return results
