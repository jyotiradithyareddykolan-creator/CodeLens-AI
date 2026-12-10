"""Change-impact analysis over the dependency graph (Phase 6, M3).

Reverse breadth-first traversal from the changed files / symbols over inbound edges:

=============================  ======  ===================================
edge                           weight  traversed
=============================  ======  ===================================
CALLS, resolved                1.0     always
INHERITS / IMPLEMENTS          0.9     always (base -> subclass)
IMPORTS of the symbol          0.8     always (importing module)
IMPORTS of the whole module    0.5     always
CALLS, inferred                0.4     ``include_possible``
CALLS, ambiguous               0.25/n  ``include_possible`` (n candidates)
override of a base method      0.25    ``include_possible`` (dynamic dispatch)
unresolved/external/dynamic    -       never
=============================  ======  ===================================

score = best path product x 0.6^(depth-1), +0.1 for public/exported symbols. Depth 1
is *direct* impact, deeper levels are *indirect*. The first (shortest) path found is
kept as the explanation. A dependency means code *may* be affected, not that it breaks.
One batched query per level (plus at most two for constructors/overrides); the walk
stops at ``MAX_NODES`` reached nodes or ``MAX_EDGES`` examined edges (``truncated``).
"""

import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.graph.queries import (
    SYMBOL_COLUMNS,
    GraphNotFound,
    file_node,
    locate,
    module_of,
    node_from_row,
    status_of,
)
from app.graph.schemas import GraphNode, ImpactGroup, ImpactItem, ImpactRequest, ImpactResponse, ImpactStep
from app.models import CodeSymbol, Dependency, IndexedFile, Repository

DEFAULT_DEPTH = 3
MAX_DEPTH = 6
MAX_NODES = 500
MAX_EDGES = 2000
MAX_SEED_SYMBOLS = 300
DECAY = 0.6
PUBLIC_BONUS = 0.1
WEIGHTS = {"CALLS": 1.0, "INHERITS": 0.9, "IMPLEMENTS": 0.9, "IMPORTS_SYMBOL": 0.8, "IMPORTS_MODULE": 0.5,
           "inferred": 0.4, "ambiguous": 0.25, "OVERRIDE": 0.25}
CONSTRUCTORS = ("__init__", "constructor")


@dataclass
class _Reach:
    node: GraphNode
    symbol_id: Optional[uuid.UUID]
    file_id: uuid.UUID
    name: Optional[str]
    parent: Optional[str]
    depth: int
    product: float
    possible: bool
    relationship: str
    resolution: str
    via: List[ImpactStep] = field(default_factory=list)
    ancestors: Set[str] = field(default_factory=set)


def _resolution_rank(value: str) -> int:
    return {"resolved": 0, "inferred": 1, "ambiguous": 2}.get(value, 3)


def _phrase(step: ImpactStep, labels: Dict[str, str]) -> str:
    source, target = labels.get(step.source, step.source), labels.get(step.target, step.target)
    where = f" ({step.file_path}:{step.line})" if step.file_path and step.line else ""
    if step.relationship == "CALLS":
        verb = {"resolved": "calls", "inferred": "possibly calls (inferred from the method name)",
                "ambiguous": "may call (ambiguous call)"}.get(step.resolution, "calls")
        return f"`{source}` {verb} `{target}`{where}"
    if step.relationship == "OVERRIDE":
        return f"`{source}` calls `{target}` through a base method it may dispatch to (override){where}"
    if step.relationship in ("INHERITS", "IMPLEMENTS"):
        verb = "extends" if step.relationship == "INHERITS" else "implements"
        return f"`{source}` {verb} `{target}`{where}"
    if step.relationship == "IMPORTS_SYMBOL":
        if step.name and step.name != target:
            return f"`{source}` imports `{step.name}` from `{target}`{where}"
        return f"`{source}` imports `{target}`{where}"
    if step.relationship == "IMPORTS_MODULE":
        return f"`{source}` imports the module `{target}`{where}"
    return f"`{source}` depends on `{target}`{where}"


class ImpactEngine:
    def __init__(self, session: AsyncSession, repo: Repository, request: ImpactRequest):
        self.session = session
        self.repo = repo
        self.depth = max(1, min(request.depth, MAX_DEPTH))
        self.include_possible = request.include_possible
        self.include_tests = request.include_tests
        self.request = request
        self.reached: Dict[str, _Reach] = {}
        self.seeds: Dict[str, _Reach] = {}
        self.edges_examined = 0
        self.truncated = False
        self.cycles: List[List[str]] = []
        self.labels: Dict[str, str] = {}

    # ---------------------------------------------------------------- seeds

    async def _seed(self) -> List[GraphNode]:
        targets: List[GraphNode] = []
        for target in self.request.targets:
            located = await locate(self.session, self.repo.id, target.file_path, target.qualified_name)
            targets.append(located.node)
            if located.symbol_id is None:  # a file: the module plus every symbol in it
                self._add_seed(_Reach(located.node, None, located.file_id, None, None, 0, 1.0, False, "", ""))
                rows = (await self.session.execute(
                    select(*SYMBOL_COLUMNS).where(CodeSymbol.file_id == located.file_id)
                    .order_by(CodeSymbol.start_line).limit(MAX_SEED_SYMBOLS))).all()
            else:
                self._add_seed(_Reach(located.node, located.symbol_id, located.file_id, located.name,
                                      located.parent, 0, 1.0, False, "", ""))
                rows = []
                if located.symbol_kind in ("class", "interface"):  # a class: its members too
                    prefix = f"{located.node.qualified_name}."
                    rows = (await self.session.execute(
                        select(*SYMBOL_COLUMNS).where(CodeSymbol.file_id == located.file_id,
                                                      CodeSymbol.qualified_name.like(prefix.replace("%", r"\%")
                                                                                     .replace("_", r"\_") + "%",
                                                                                     escape="\\"))
                        .limit(MAX_SEED_SYMBOLS))).all()
            for row in rows:
                node = node_from_row(located.node.file_path, row, located.node.language, located.node.is_test)
                self._add_seed(_Reach(node, row.id, located.file_id, row.name, row.parent_name, 0, 1.0, False, "", ""))
        return targets

    def _add_seed(self, reach: _Reach) -> None:
        reach.ancestors = {reach.node.key}
        self.seeds.setdefault(reach.node.key, reach)
        self.labels[reach.node.key] = reach.node.label

    # ------------------------------------------------------------- traversal

    async def run(self) -> ImpactResponse:
        targets = await self._seed()
        ambiguous = await self._ambiguous_rows() if self.include_possible else {}
        frontier = list(self.seeds.values())
        for level in range(1, self.depth + 1):
            if not frontier or self.truncated:
                break
            frontier = await self._expand(frontier, level, ambiguous, tests_only=False)
        if self.include_tests and frontier and not self.truncated:
            # One more level, collecting only tests that reach the boundary.
            await self._expand(frontier, self.depth + 1, ambiguous, tests_only=True)
        return self._response(targets)

    async def _ambiguous_rows(self) -> Dict[str, list]:
        """Ambiguous call sites indexed by candidate key (one query per request)."""
        rows = (await self.session.execute(
            self._edge_select().where(Dependency.repository_id == self.repo.id,
                                      Dependency.relationship_type == "CALLS",
                                      Dependency.resolution == "ambiguous")
            .limit(MAX_EDGES * 5))).all()
        out: Dict[str, list] = {}
        for row in rows:
            for key in row.candidates or []:
                out.setdefault(key, []).append(row)
        return out

    def _edge_select(self):
        self._src_sym = aliased(CodeSymbol)
        self._src_file = aliased(IndexedFile)
        s, f = self._src_sym, self._src_file
        return (select(Dependency.id, Dependency.relationship_type, Dependency.resolution, Dependency.confidence,
                       Dependency.target_symbol_id, Dependency.target_file_id, Dependency.imported_name,
                       Dependency.line, Dependency.candidates, Dependency.source_file_id,
                       s.id.label("s_id"), s.name.label("s_name"), s.qualified_name.label("s_qname"),
                       s.symbol_type.label("s_kind"), s.parent_name.label("s_parent"),
                       s.is_exported.label("s_exported"), s.start_line.label("s_start"), s.end_line.label("s_end"),
                       s.signature.label("s_signature"),
                       f.file_path.label("f_path"), f.language.label("f_language"), f.is_test.label("f_test"))
                .join(f, f.id == Dependency.source_file_id)
                .outerjoin(s, s.id == Dependency.source_symbol_id))

    async def _expand(self, frontier: Sequence[_Reach], level: int, ambiguous: Dict[str, list],
                      tests_only: bool) -> List[_Reach]:
        by_symbol: Dict[uuid.UUID, _Reach] = {r.symbol_id: r for r in frontier if r.symbol_id is not None}
        # Constructors are reached through calls / instantiations of their class.
        ctor_parents = [(r.file_id, r.parent, r) for r in frontier
                        if r.symbol_id is not None and r.name in CONSTRUCTORS and r.parent]
        via_class: Dict[uuid.UUID, _Reach] = {}
        if ctor_parents:
            rows = (await self.session.execute(
                select(CodeSymbol.id, CodeSymbol.file_id, CodeSymbol.qualified_name)
                .where(or_(*[and_(CodeSymbol.file_id == fid, CodeSymbol.qualified_name == parent)
                             for fid, parent, _ in ctor_parents])))).all()
            for row in rows:
                for fid, parent, reach in ctor_parents:
                    if row.file_id == fid and row.qualified_name == parent and row.id not in by_symbol:
                        via_class[row.id] = reach
        # Overrides: callers of a base method may dispatch to the changed override.
        via_override: Dict[uuid.UUID, _Reach] = {}
        if self.include_possible:
            via_override = await self._override_bases([r for r in frontier if r.symbol_id and r.parent])
        # Importers: whole-module imports of frontier files, symbol imports of frontier top-level symbols.
        module_files = {r.file_id: r for r in frontier if r.symbol_id is None}
        top_symbols: Dict[Tuple[uuid.UUID, str], _Reach] = {(r.file_id, r.name): r for r in frontier
                                                           if r.symbol_id is not None and r.parent is None and r.name}
        import_files = set(module_files) | {fid for fid, _ in top_symbols}

        symbol_ids = list(set(by_symbol) | set(via_class) | set(via_override))
        conditions = []
        resolutions = ("resolved", "inferred") if self.include_possible else ("resolved",)
        if symbol_ids:
            conditions.append(and_(Dependency.relationship_type.in_(("CALLS", "INHERITS", "IMPLEMENTS")),
                                   Dependency.resolution.in_(resolutions),
                                   Dependency.target_symbol_id.in_(symbol_ids)))
        if import_files:
            conditions.append(and_(Dependency.relationship_type.in_(("IMPORTS", "REEXPORTS")),
                                   Dependency.resolution == "resolved",
                                   Dependency.target_file_id.in_(list(import_files)),
                                   Dependency.source_file_id != Dependency.target_file_id))
        rows = []
        budget = MAX_EDGES - self.edges_examined
        if conditions and budget > 0:
            rows = (await self.session.execute(
                self._edge_select().where(Dependency.repository_id == self.repo.id, or_(*conditions))
                .order_by(Dependency.relationship_type, Dependency.id).limit(budget + 1))).all()
        if len(rows) > budget:
            rows = rows[:budget]
            self.truncated = True
        self.edges_examined += len(rows)
        candidates: List[Tuple[_Reach, object, str, float, str]] = []  # (from, row, relationship, weight, resolution)
        call_sources: Set[Tuple[uuid.UUID, uuid.UUID]] = set()  # (source file, target file) reached by calls
        for row in rows:
            if row.relationship_type in ("CALLS", "INHERITS", "IMPLEMENTS"):
                origin = by_symbol.get(row.target_symbol_id)
                relationship = row.relationship_type
                weight = WEIGHTS[relationship] if row.resolution == "resolved" else WEIGHTS["inferred"]
                if origin is None and row.target_symbol_id in via_class:
                    origin = via_class[row.target_symbol_id]
                elif origin is None and row.target_symbol_id in via_override:
                    origin, relationship, weight = via_override[row.target_symbol_id], "OVERRIDE", WEIGHTS["OVERRIDE"]
                if origin is None:
                    continue
                candidates.append((origin, row, relationship, weight, row.resolution))
                if row.relationship_type == "CALLS":
                    call_sources.add((row.source_file_id, origin.file_id))
        for row in rows:
            if row.relationship_type not in ("IMPORTS", "REEXPORTS"):
                continue
            if (row.source_file_id, row.target_file_id) in call_sources:
                continue  # its calls already explain the dependency, symbol by symbol
            symbol_origin = top_symbols.get((row.target_file_id, row.imported_name)) if row.imported_name else None
            if symbol_origin is not None:
                candidates.append((symbol_origin, row, "IMPORTS_SYMBOL", WEIGHTS["IMPORTS_SYMBOL"], "resolved"))
            elif row.target_file_id in module_files:
                weight = WEIGHTS["IMPORTS_MODULE"] if row.imported_name in (None, "*") else WEIGHTS["IMPORTS_SYMBOL"]
                kind = "IMPORTS_MODULE" if row.imported_name in (None, "*") else "IMPORTS_SYMBOL"
                candidates.append((module_files[row.target_file_id], row, kind, weight, "resolved"))
        if self.include_possible:
            for reach in frontier:
                for row in ambiguous.get(reach.node.key, []):
                    count = max(1, len(row.candidates or []))
                    candidates.append((reach, row, "CALLS", WEIGHTS["ambiguous"] / count, "ambiguous"))

        nxt: List[_Reach] = []
        for origin, row, relationship, weight, resolution in candidates:
            reach = self._source_reach(row, relationship)
            if reach is None or (tests_only and not reach.node.is_test):
                continue
            key = reach.node.key
            if key in origin.ancestors:
                cycle = [key] + [s.target for s in origin.via[::-1]] + ([origin.node.key] if origin.node.key != key else [])
                if len(self.cycles) < 20 and cycle not in self.cycles:
                    self.cycles.append(list(dict.fromkeys(cycle)))
                continue
            if key in self.seeds:
                continue
            product = origin.product * weight
            step = ImpactStep(source=key, target=origin.node.key,
                              relationship=relationship, resolution=resolution,
                              file_path=row.f_path, line=row.line,
                              name=row.imported_name if relationship.startswith("IMPORTS") else None)
            existing = self.reached.get(key)
            if existing is not None:
                if product > existing.product and existing.depth == level:
                    existing.product = product
                continue
            if len(self.reached) >= MAX_NODES:
                self.truncated = True
                break
            reach.depth = level
            reach.product = product
            reach.relationship = relationship
            reach.resolution = resolution if _resolution_rank(resolution) > _resolution_rank(origin.resolution or "resolved") \
                else (origin.resolution or resolution)
            reach.possible = origin.possible or resolution in ("inferred", "ambiguous") or relationship == "OVERRIDE"
            reach.via = origin.via + [step]
            reach.ancestors = origin.ancestors | {key}
            self.reached[key] = reach
            self.labels[key] = reach.node.label
            nxt.append(reach)
        return nxt

    def _source_reach(self, row, relationship: str) -> Optional[_Reach]:
        if relationship in ("IMPORTS_SYMBOL", "IMPORTS_MODULE") or row.s_id is None:
            node = file_node(row.f_path, row.f_language, row.f_test)
            return _Reach(node, None, row.source_file_id, None, None, 0, 0.0, False, relationship, "resolved")
        node = node_from_row(row.f_path, _SymbolRow(row), row.f_language, row.f_test)
        return _Reach(node, row.s_id, row.source_file_id, row.s_name, row.s_parent, 0, 0.0, False, relationship,
                      "resolved")

    async def _override_bases(self, methods: Sequence[_Reach]) -> Dict[uuid.UUID, _Reach]:
        """Base-class methods that frontier methods override (callers may dispatch to the override)."""
        if not methods:
            return {}
        parents = {(m.file_id, m.parent) for m in methods}
        cls_rows = (await self.session.execute(
            select(CodeSymbol.id, CodeSymbol.file_id, CodeSymbol.qualified_name)
            .where(or_(*[and_(CodeSymbol.file_id == fid, CodeSymbol.qualified_name == parent)
                         for fid, parent in parents]), CodeSymbol.symbol_type == "class"))).all()
        if not cls_rows:
            return {}
        cls_by_id = {r.id: (r.file_id, r.qualified_name) for r in cls_rows}
        base_sym = aliased(CodeSymbol)
        method_sym = aliased(CodeSymbol)
        rows = (await self.session.execute(
            select(Dependency.source_symbol_id, method_sym.id, method_sym.name)
            .join(base_sym, base_sym.id == Dependency.target_symbol_id)
            .join(method_sym, and_(method_sym.file_id == base_sym.file_id,
                                   method_sym.parent_name == base_sym.qualified_name))
            .where(Dependency.repository_id == self.repo.id, Dependency.relationship_type == "INHERITS",
                   Dependency.resolution == "resolved", Dependency.source_symbol_id.in_(list(cls_by_id)))
        )).all()
        out: Dict[uuid.UUID, _Reach] = {}
        for cls_id, base_method_id, name in rows:
            fid, cls_q = cls_by_id[cls_id]
            for m in methods:
                if m.file_id == fid and m.parent == cls_q and m.name == name and name not in CONSTRUCTORS:
                    out.setdefault(base_method_id, m)
        return out

    # -------------------------------------------------------------- response

    def _item(self, reach: _Reach) -> ImpactItem:
        score = reach.product * DECAY ** (reach.depth - 1)
        if reach.node.is_exported or (reach.node.qualified_name and not reach.node.qualified_name.split(".")[-1]
                                      .startswith("_")):
            score += PUBLIC_BONUS * (reach.product > 0)
        score = round(min(score, 1.1), 4)
        steps = list(reversed(reach.via))
        explanation = "; ".join(_phrase(step, self.labels) for step in steps)
        if reach.possible:
            explanation = "Possible relationship: " + explanation
        test_relation = None
        if reach.node.is_test:
            if any(s.relationship in ("IMPORTS_MODULE", "IMPORTS_SYMBOL") for s in reach.via):
                test_relation = "imports_module"
            else:
                test_relation = "direct" if reach.depth == 1 else "indirect"
        return ImpactItem(node=reach.node, depth=reach.depth, direct=reach.depth == 1, score=score,
                          relationship=reach.relationship, resolution=reach.resolution, possible=reach.possible,
                          via=reach.via, explanation=explanation, test_relation=test_relation)

    def _response(self, targets: List[GraphNode]) -> ImpactResponse:
        items = [self._item(r) for r in self.reached.values()]
        items.sort(key=lambda i: (-i.score, i.depth, i.node.key))
        tests = [i for i in items if i.node.is_test]
        code = [i for i in items if not i.node.is_test and i.depth <= self.depth]
        files: Dict[str, ImpactGroup] = {}
        modules: Dict[str, ImpactGroup] = {}
        classes: Dict[str, ImpactGroup] = {}
        for item in code:
            path = item.node.file_path or ""
            for groups, key, label in ((files, path, path), (modules, module_of(path), module_of(path))):
                group = groups.setdefault(key, ImpactGroup(key=key, label=label, count=0, min_depth=item.depth))
                group.count += 1
                group.direct += int(item.direct)
                group.min_depth = min(group.min_depth, item.depth)
            qualified = item.node.qualified_name
            cls = None
            if item.node.kind in ("class", "interface"):
                cls = qualified
            elif item.node.kind == "method" and qualified and "." in qualified:
                cls = qualified.rsplit(".", 1)[0]
            if cls:
                key = f"{path}::{cls}"
                group = classes.setdefault(key, ImpactGroup(key=key, label=cls, count=0, min_depth=item.depth))
                group.count += 1
                group.direct += int(item.direct)
                group.min_depth = min(group.min_depth, item.depth)
        seed_files = {t.file_path for t in targets}
        for cycle in (self.repo.graph_stats or {}).get("import_cycles", []):
            if seed_files & set(cycle) and cycle not in self.cycles:
                self.cycles.append(cycle)
        order = lambda g: (-g.direct, -g.count, g.key)  # noqa: E731
        return ImpactResponse(
            graph_commit_sha=self.repo.graph_commit_sha, graph_status=status_of(self.repo), targets=targets,
            items=code, tests=tests, files=sorted(files.values(), key=order),
            modules=sorted(modules.values(), key=order), classes=sorted(classes.values(), key=order),
            cycles=self.cycles, truncated=self.truncated,
            counts={"direct": sum(1 for i in code if i.direct), "indirect": sum(1 for i in code if not i.direct),
                    "tests": len(tests), "possible": sum(1 for i in code if i.possible),
                    "edges_examined": self.edges_examined},
            limits={"depth": self.depth, "max_depth": MAX_DEPTH, "max_nodes": MAX_NODES, "max_edges": MAX_EDGES},
        )


class _SymbolRow:
    """Adapter: the joined source-symbol columns under the names ``node_from_row`` expects."""

    def __init__(self, row):
        self.name, self.qualified_name, self.symbol_type = row.s_name, row.s_qname, row.s_kind
        self.is_exported, self.start_line, self.end_line = row.s_exported, row.s_start, row.s_end
        self.signature = row.s_signature


async def analyze_impact(session: AsyncSession, repo: Repository, request: ImpactRequest) -> ImpactResponse:
    """Run the impact traversal. Raises ``GraphNotFound`` for unknown targets."""
    return await ImpactEngine(session, repo, request).run()


__all__ = ["DEFAULT_DEPTH", "MAX_DEPTH", "MAX_EDGES", "MAX_NODES", "GraphNotFound", "ImpactEngine", "analyze_impact"]
