"""Dependency-graph evidence for a pull request analysis (Phase 6, M5).

The repository graph describes the *indexed* commit. For every changed file the indexed
blob is compared with the PR's merge-base version (git blob SHA of the base text):
when they differ the graph evidence for that file is labelled ``stale`` (line numbers
and callers may have moved). Without a usable graph (never built, built by an older
version, not indexed) the analysis falls back to the Phase 5 import table and says so.

Only ``resolved`` calls are reported as call sites; inferred / ambiguous calls are kept
separately as *possible* call sites and never described as confirmed.
"""

import hashlib
import logging
import uuid
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.graph.impact import ImpactEngine
from app.graph.queries import candidates_clause, status_of
from app.graph.schemas import ImpactItem, ImpactRequest, ImpactTarget
from app.models import CodeSymbol, Dependency, IndexedFile, IndexingJob, Repository

logger = logging.getLogger(__name__)

MAX_GRAPH_SYMBOLS = 30  # changed symbols looked up in the graph
MAX_ENGINE_TARGETS = 20  # changed symbols traversed for indirect impact
MAX_CALL_SITES = 400
IMPACT_DEPTH = 3
CONSTRUCTORS = ("__init__", "constructor")


def git_blob_sha(text: str) -> str:
    data = text.encode("utf-8")
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324 (git object id)


@dataclass
class CallSite:
    caller_key: str  # path::qualified_name, or the file path for module-level code
    caller: str
    file_path: str
    line: Optional[int]
    relationship: str  # CALLS | INHERITS | IMPLEMENTS
    resolution: str  # resolved | inferred | ambiguous
    confidence: Optional[str]
    is_test: bool
    kind: Optional[str] = None

    @property
    def confirmed(self) -> bool:
        return self.resolution == "resolved"

    def label(self) -> str:
        where = f"{self.file_path}:{self.line}" if self.line else self.file_path
        return f"`{self.caller}` ({where})"


@dataclass
class SymbolEvidence:
    key: str
    callers: List[CallSite] = field(default_factory=list)
    indirect: List[ImpactItem] = field(default_factory=list)
    tests: List[ImpactItem] = field(default_factory=list)

    @property
    def confirmed_callers(self) -> List[CallSite]:
        return [c for c in self.callers if c.confirmed]

    @property
    def possible_callers(self) -> List[CallSite]:
        return [c for c in self.callers if not c.confirmed]

    @property
    def confirmed_tests(self) -> List[ImpactItem]:
        """Tests whose whole path to the symbol is confirmed (no inferred/ambiguous/override step)."""
        return [t for t in self.tests if not t.possible]

    @property
    def possible_tests(self) -> List[ImpactItem]:
        return [t for t in self.tests if t.possible]


@dataclass
class GraphEvidence:
    used: bool
    reason: Optional[str] = None  # why the graph was not used (fallback to imports)
    graph_commit: Optional[str] = None
    stale_files: Set[str] = field(default_factory=set)  # base paths whose indexed version differs
    unindexed_files: Set[str] = field(default_factory=set)
    symbols: Dict[str, SymbolEvidence] = field(default_factory=dict)
    untested_callers: int = 0
    truncated: bool = False
    # Phase 7: the indexed commit the graph should match, whether the graph lags behind it,
    # and whether newer indexing is queued / running (the snapshot may be about to change).
    index_commit: Optional[str] = None
    graph_behind_index: bool = False
    indexing_pending: bool = False

    def get(self, path: str, qualified_name: str) -> Optional[SymbolEvidence]:
        return self.symbols.get(f"{path}::{qualified_name}")

    @property
    def confidence(self) -> str:
        if not self.used:
            return "unavailable"
        return "stale" if self.stale_files or self.graph_behind_index else "current"

    def stats(self) -> Dict[str, object]:
        callers = [c for s in self.symbols.values() for c in s.callers]
        return {
            "used": self.used, "fallback": None if self.used else "imports", "reason": self.reason,
            "commit": self.graph_commit, "confidence": self.confidence,
            "stale_files": sorted(self.stale_files)[:50], "unindexed_files": sorted(self.unindexed_files)[:50],
            "symbols": len(self.symbols), "call_sites": sum(1 for c in callers if c.confirmed),
            "possible_call_sites": sum(1 for c in callers if not c.confirmed),
            "indirect_dependents": len({i.node.key for s in self.symbols.values() for i in s.indirect}),
            "tests_reaching": len({t.node.key for s in self.symbols.values() for t in s.confirmed_tests}),
            "possible_tests_reaching": len({t.node.key for s in self.symbols.values() for t in s.possible_tests}
                                           - {t.node.key for s in self.symbols.values() for t in s.confirmed_tests}),
            "untested_callers": self.untested_callers, "truncated": self.truncated,
            "index_commit": self.index_commit, "graph_behind_index": self.graph_behind_index,
            "indexing_pending": self.indexing_pending,
        }


def unavailable(reason: str) -> GraphEvidence:
    return GraphEvidence(used=False, reason=reason)


async def load_graph_evidence(session: AsyncSession, repository_id: uuid.UUID,
                              base_files: Dict[str, Optional[str]],
                              symbols: Sequence[Tuple[str, str]]) -> GraphEvidence:
    """``base_files``: base path -> merge-base text (None for added files).
    ``symbols``: (base path, qualified name) of changed / removed symbols."""
    repo = await session.get(Repository, repository_id)
    if repo is None or not repo.is_indexed:
        return unavailable("The repository is not indexed.")
    state = status_of(repo)
    if state not in ("ready", "stale"):
        return unavailable({"none": "No dependency graph has been built.",
                            "needs_rebuild": "The dependency graph needs a rebuild (built by an older version or "
                                             "from a partial parse)."}.get(state, f"Graph status: {state}."))
    pending = (await session.execute(select(IndexingJob.id).where(
        IndexingJob.repository_id == repository_id, IndexingJob.status.in_(("queued", "running"))).limit(1))
    ).first() is not None
    evidence = GraphEvidence(
        used=True, graph_commit=repo.graph_commit_sha, index_commit=repo.last_indexed_commit,
        graph_behind_index=repo.graph_commit_sha != repo.last_indexed_commit,
        # Only a queued / running job counts: a target left behind by a failed run is not "pending".
        indexing_pending=pending,
    )

    indexed = dict((await session.execute(
        select(IndexedFile.file_path, IndexedFile.file_hash).where(
            IndexedFile.repository_id == repository_id, IndexedFile.file_path.in_(list(base_files)[:500]))
    )).all()) if base_files else {}
    for path, text in base_files.items():
        if text is None:
            continue  # added in the PR: nothing to compare
        if path not in indexed:
            evidence.unindexed_files.add(path)
        elif indexed[path] != git_blob_sha(text):
            evidence.stale_files.add(path)

    wanted = list(dict.fromkeys((p, q) for p, q in symbols if p and q and q != "<module>"))[:MAX_GRAPH_SYMBOLS]
    if not wanted:
        return evidence
    for path, qname in wanted:
        evidence.symbols[f"{path}::{qname}"] = SymbolEvidence(key=f"{path}::{qname}")
    await _direct_callers(session, repository_id, wanted, evidence)
    await _indirect(session, repo, wanted, evidence)
    await _untested(session, repository_id, evidence)
    return evidence


def _pairs_clause(pairs: Iterable[Tuple[str, str]]):
    return or_(*[and_(Dependency.target_path == p, Dependency.target_qualified_name == q) for p, q in pairs])


async def _direct_callers(session: AsyncSession, repository_id: uuid.UUID, wanted: List[Tuple[str, str]],
                          evidence: GraphEvidence) -> None:
    # A constructor is called through its class.
    via_class = {(p, q.rsplit(".", 1)[0]): (p, q) for p, q in wanted
                 if "." in q and q.rsplit(".", 1)[1] in CONSTRUCTORS}
    keys = [f"{p}::{q}" for p, q in wanted]
    source_file = aliased(IndexedFile)
    source_symbol = aliased(CodeSymbol)
    rows = (await session.execute(
        select(Dependency.relationship_type, Dependency.resolution, Dependency.confidence, Dependency.line,
               Dependency.target_path, Dependency.target_qualified_name, Dependency.candidates,
               source_file.file_path, source_file.is_test, source_symbol.qualified_name, source_symbol.symbol_type)
        .join(source_file, source_file.id == Dependency.source_file_id)
        .outerjoin(source_symbol, source_symbol.id == Dependency.source_symbol_id)
        .where(Dependency.repository_id == repository_id,
               Dependency.relationship_type.in_(("CALLS", "INHERITS", "IMPLEMENTS")),
               or_(and_(Dependency.resolution.in_(("resolved", "inferred")),
                        _pairs_clause(wanted + list(via_class))),
                   and_(Dependency.resolution == "ambiguous", Dependency.relationship_type == "CALLS",
                        candidates_clause(keys))))
        .order_by(source_file.file_path, Dependency.line).limit(MAX_CALL_SITES + 1))).all()
    if len(rows) > MAX_CALL_SITES:
        evidence.truncated = True
        rows = rows[:MAX_CALL_SITES]
    for row in rows:
        if row.resolution == "ambiguous":
            targets = [k for k in (row.candidates or []) if k in evidence.symbols]
        else:
            pair = (row.target_path, row.target_qualified_name)
            if pair in via_class and row.relationship_type == "CALLS":
                pair = via_class[pair]
            targets = [f"{pair[0]}::{pair[1]}"] if f"{pair[0]}::{pair[1]}" in evidence.symbols else []
        caller = row.qualified_name or "<module>"
        site = CallSite(caller_key=f"{row.file_path}::{row.qualified_name}" if row.qualified_name else row.file_path,
                        caller=caller, file_path=row.file_path, line=row.line, relationship=row.relationship_type,
                        resolution=row.resolution, confidence=row.confidence, is_test=row.is_test,
                        kind=row.symbol_type)
        for key in targets:
            evidence.symbols[key].callers.append(site)


async def _indirect(session: AsyncSession, repo: Repository, wanted: List[Tuple[str, str]],
                    evidence: GraphEvidence) -> None:
    present = {(r.file_path, r.qualified_name) for r in (await session.execute(
        select(IndexedFile.file_path, CodeSymbol.qualified_name).join(CodeSymbol, CodeSymbol.file_id == IndexedFile.id)
        .where(IndexedFile.repository_id == repo.id, _symbol_pairs(wanted)))).all()}
    targets = [ImpactTarget(file_path=p, qualified_name=q) for p, q in wanted if (p, q) in present][:MAX_ENGINE_TARGETS]
    if not targets:
        return
    engine = ImpactEngine(session, repo, ImpactRequest(targets=targets, depth=IMPACT_DEPTH, include_possible=True,
                                                       include_tests=True))
    result = await engine.run()
    evidence.truncated |= result.truncated
    for item in result.items + result.tests:
        seed = item.via[0].target if item.via else None
        # Seeds of a class include its members: attribute to the changed symbol itself.
        owner = next((k for k in evidence.symbols if seed and (seed == k or seed.startswith(k + "."))), None)
        if owner is None:
            continue
        bucket = evidence.symbols[owner].tests if item.node.is_test else evidence.symbols[owner].indirect
        bucket.append(item)


def _symbol_pairs(pairs: Iterable[Tuple[str, str]]):
    return or_(*[and_(IndexedFile.file_path == p, CodeSymbol.qualified_name == q) for p, q in pairs])


async def _untested(session: AsyncSession, repository_id: uuid.UUID, evidence: GraphEvidence) -> None:
    """Confirmed non-test callers that no test calls directly."""
    callers = {c.caller_key for s in evidence.symbols.values() for c in s.confirmed_callers
               if not c.is_test and "::" in c.caller_key}
    if not callers:
        return
    pairs = [tuple(k.split("::", 1)) for k in callers]
    tested = {f"{p}::{q}" for p, q in (await session.execute(
        select(Dependency.target_path, Dependency.target_qualified_name).where(
            Dependency.repository_id == repository_id, Dependency.relationship_type == "CALLS",
            Dependency.resolution == "resolved", Dependency.is_test_source.is_(True), _pairs_clause(pairs))
    )).all()}
    # Only confirmed test paths count as coverage; a possible path must not hide an untested caller.
    reached_by_tests = {k for s in evidence.symbols.values() for t in s.confirmed_tests for step in t.via
                        for k in (step.target,)}
    evidence.untested_callers = len(callers - tested - reached_by_tests)


def describe_call_sites(evidence: SymbolEvidence, graph: GraphEvidence, base_path: str, limit: int = 5) -> str:
    """Plain-text sentence(s) about a symbol's graph callers for a finding explanation."""
    parts = []
    confirmed = evidence.confirmed_callers
    possible = evidence.possible_callers
    commit = f" (commit {graph.graph_commit[:12]})" if graph.graph_commit else ""
    if confirmed:
        listed = ", ".join(c.label() for c in confirmed[:limit])
        parts.append(f"The dependency graph{commit} shows {len(confirmed)} call site(s): {listed}"
                     f"{' ...' if len(confirmed) > limit else ''}.")
    if possible:
        listed = ", ".join(c.label() for c in possible[:3])
        parts.append(f"{len(possible)} possible call site(s) were inferred from method names or are ambiguous "
                     f"(not confirmed): {listed}{' ...' if len(possible) > 3 else ''}.")
    if evidence.indirect:
        parts.append(f"{len({i.node.key for i in evidence.indirect if not i.direct})} more symbol(s) depend on it "
                     f"indirectly.")
    if parts and base_path in graph.stale_files:
        parts.append("The graph was built from a different version of this file than the PR's merge base, so "
                     "some call sites may have moved.")
    return " ".join(parts)
