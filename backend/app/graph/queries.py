"""Graph queries for the dependency explorer (Phase 6, M3).

Every query is scoped to one repository id (ownership is checked by the API before
calling these) and bounded. Traversals issue one batched query per level, never one
query per node. Only ``resolved`` edges are confirmed relationships; ``inferred`` and
``ambiguous`` ones are returned only on request and flagged ``possible``; unresolved,
external and dynamic sites are counted (``hidden``) or listed by ``unresolved``.
"""

import posixpath
import uuid
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy import String, and_, cast, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.graph.build import EXTRACTION_VERSION
from app.graph.schemas import (
    GraphEdge,
    GraphNode,
    OverviewResponse,
    Relation,
    RelationsResponse,
    SearchResponse,
    SubgraphResponse,
    UnresolvedItem,
    UnresolvedResponse,
)
from app.indexing.store import escape_like
from app.models import CodeSymbol, Dependency, IndexedFile, Repository

CONFIRMED = ("resolved",)
POSSIBLE = ("inferred", "ambiguous")
HIDDEN = ("unresolved", "external", "dynamic")
SYMBOL_EDGE_TYPES = ("CALLS", "INHERITS", "IMPLEMENTS")
FILE_EDGE_TYPES = ("IMPORTS", "REEXPORTS", "CALLS", "INHERITS", "IMPLEMENTS")
ALL_TYPES = FILE_EDGE_TYPES + ("CONTAINS",)
MAX_NEIGHBORHOOD_NODES = 150
MAX_LEVEL_ROWS = 2000
_IN_BATCH = 500


class GraphNotFound(Exception):
    """The requested file or symbol is not in the repository's indexed snapshot."""


# ------------------------------------------------------------------ helpers

def module_of(path: str) -> str:
    return posixpath.dirname(path) or "."


def file_node(path: str, language: Optional[str] = None, is_test: bool = False) -> GraphNode:
    return GraphNode(key=path, kind="file", label=posixpath.basename(path) or path, file_path=path,
                     module=module_of(path), language=language, is_test=is_test)


def symbol_node(path: str, *, name: str, qualified_name: Optional[str], kind: str, is_exported: bool = False,
                start_line: Optional[int] = None, end_line: Optional[int] = None, signature: Optional[str] = None,
                language: Optional[str] = None, is_test: bool = False) -> GraphNode:
    qualified = qualified_name or name
    return GraphNode(key=f"{path}::{qualified}", kind=kind, label=qualified, file_path=path,
                     qualified_name=qualified, module=module_of(path), language=language,
                     start_line=start_line, end_line=end_line, signature=signature, is_test=is_test,
                     is_exported=is_exported)


def split_key(key: str) -> Tuple[str, Optional[str]]:
    path, sep, qualified = key.partition("::")
    return path, (qualified if sep else None)


def allowed_resolutions(include_possible: bool) -> Tuple[str, ...]:
    return CONFIRMED + POSSIBLE if include_possible else CONFIRMED


def _batched(items: Sequence, size: int = _IN_BATCH) -> Iterable[Sequence]:
    items = list(items)
    for start in range(0, len(items), size):
        yield items[start:start + size]


def status_of(repo: Repository) -> str:
    if repo.graph_status == "ready" and repo.graph_version != EXTRACTION_VERSION:
        return "needs_rebuild"
    if repo.graph_status == "ready" and repo.graph_commit_sha != repo.last_indexed_commit:
        return "stale"
    return repo.graph_status or "none"


async def begin_snapshot_read(db: AsyncSession) -> None:
    """Run the following multi-query read in one consistent PostgreSQL snapshot.

    Ends the current (read-only) transaction and starts a REPEATABLE READ one, so a
    traversal never sees half of a concurrent index update. No-op on SQLite.
    """
    if db.get_bind().dialect.name != "postgresql":
        return
    await db.commit()
    await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})


SYMBOL_COLUMNS = (CodeSymbol.id, CodeSymbol.name, CodeSymbol.qualified_name, CodeSymbol.symbol_type,
                  CodeSymbol.parent_name, CodeSymbol.is_exported, CodeSymbol.start_line, CodeSymbol.end_line,
                  CodeSymbol.signature, CodeSymbol.file_id)


def node_from_row(path: str, row, language: Optional[str], is_test: bool) -> GraphNode:
    return symbol_node(path, name=row.name, qualified_name=row.qualified_name, kind=row.symbol_type,
                       is_exported=row.is_exported, start_line=row.start_line, end_line=row.end_line,
                       signature=row.signature, language=language, is_test=is_test)


@dataclass
class Located:
    node: GraphNode
    file_id: uuid.UUID
    symbol_id: Optional[uuid.UUID]
    symbol_kind: Optional[str]
    parent: Optional[str]
    name: Optional[str]


async def locate(session: AsyncSession, repository_id: uuid.UUID, file_path: str,
                 qualified_name: Optional[str]) -> Located:
    file = (await session.execute(
        select(IndexedFile.id, IndexedFile.file_path, IndexedFile.language, IndexedFile.is_test)
        .where(IndexedFile.repository_id == repository_id, IndexedFile.file_path == file_path,
               IndexedFile.skip_reason.is_(None))
    )).first()
    if file is None:
        raise GraphNotFound("File not found in the indexed snapshot")
    if not qualified_name:
        return Located(file_node(file.file_path, file.language, file.is_test), file.id, None, None, None, None)
    sym = (await session.execute(
        select(*SYMBOL_COLUMNS).where(CodeSymbol.file_id == file.id, CodeSymbol.qualified_name == qualified_name)
        .order_by(CodeSymbol.start_byte).limit(1)
    )).first()
    if sym is None:
        raise GraphNotFound("Symbol not found in the indexed snapshot")
    return Located(node_from_row(file.file_path, sym, file.language, file.is_test), file.id, sym.id,
                   sym.symbol_type, sym.parent_name, sym.name)


async def _symbol_nodes(session: AsyncSession, repository_id: uuid.UUID,
                        ids: Iterable[uuid.UUID]) -> Dict[uuid.UUID, GraphNode]:
    out: Dict[uuid.UUID, GraphNode] = {}
    for batch in _batched([i for i in set(ids) if i is not None]):
        rows = await session.execute(
            select(*SYMBOL_COLUMNS, IndexedFile.file_path, IndexedFile.language, IndexedFile.is_test)
            .join(IndexedFile, IndexedFile.id == CodeSymbol.file_id)
            .where(IndexedFile.repository_id == repository_id, CodeSymbol.id.in_(list(batch)))
        )
        for row in rows:
            out[row.id] = node_from_row(row.file_path, row, row.language, row.is_test)
    return out


async def _symbols_by_keys(session: AsyncSession, repository_id: uuid.UUID,
                           keys: Iterable[str]) -> Dict[str, GraphNode]:
    wanted: Dict[str, Set[str]] = {}
    for key in keys:
        path, qualified = split_key(key)
        if qualified:
            wanted.setdefault(path, set()).add(qualified)
    out: Dict[str, GraphNode] = {}
    if not wanted:
        return out
    rows = await session.execute(
        select(*SYMBOL_COLUMNS, IndexedFile.file_path, IndexedFile.language, IndexedFile.is_test)
        .join(IndexedFile, IndexedFile.id == CodeSymbol.file_id)
        .where(IndexedFile.repository_id == repository_id, IndexedFile.file_path.in_(list(wanted)),
               CodeSymbol.qualified_name.in_(sorted({q for qs in wanted.values() for q in qs})))
    )
    for row in rows:
        if row.qualified_name in wanted.get(row.file_path, ()):
            node = node_from_row(row.file_path, row, row.language, row.is_test)
            out.setdefault(node.key, node)
    return out


def candidates_clause(keys: Iterable[str]):
    """Ambiguous rows listing any of ``keys`` among their candidates (JSON text match)."""
    terms = [cast(Dependency.candidates, String).like(f'%"{escape_like(k)}"%', escape="\\") for k in keys]
    return or_(*terms) if terms else text("1 = 0")


# ------------------------------------------------------------------ overview

async def overview(session: AsyncSession, repo: Repository, level: str, limit: int) -> OverviewResponse:
    files = {row.id: row for row in await session.execute(
        select(IndexedFile.id, IndexedFile.file_path, IndexedFile.language, IndexedFile.is_test)
        .where(IndexedFile.repository_id == repo.id, IndexedFile.skip_reason.is_(None)))}
    pairs = (await session.execute(
        select(Dependency.source_file_id, Dependency.target_file_id, func.count())
        .where(Dependency.repository_id == repo.id, Dependency.resolution == "resolved",
               Dependency.target_file_id.is_not(None), Dependency.source_file_id != Dependency.target_file_id,
               Dependency.relationship_type.in_(FILE_EDGE_TYPES))
        .group_by(Dependency.source_file_id, Dependency.target_file_id)
    )).all()

    def key_of(file_id) -> Optional[str]:
        row = files.get(file_id)
        if row is None:
            return None
        return f"module:{module_of(row.file_path)}" if level == "module" else row.file_path

    weights: Dict[Tuple[str, str], int] = {}
    for source, target, count in pairs:
        a, b = key_of(source), key_of(target)
        if a and b and a != b:
            weights[(a, b)] = weights.get((a, b), 0) + count
    fan_in: Dict[str, int] = {}
    fan_out: Dict[str, int] = {}
    for (a, b), count in weights.items():
        fan_out[a] = fan_out.get(a, 0) + 1
        fan_in[b] = fan_in.get(b, 0) + 1

    nodes: Dict[str, GraphNode] = {}
    if level == "module":
        members: Dict[str, int] = {}
        tests: Dict[str, int] = {}
        for row in files.values():
            module = module_of(row.file_path)
            members[module] = members.get(module, 0) + 1
            tests[module] = tests.get(module, 0) + int(row.is_test)
        for module, count in members.items():
            key = f"module:{module}"
            nodes[key] = GraphNode(key=key, kind="module", label=module, module=module, member_count=count,
                                   is_test=tests[module] == count)
    else:
        for row in files.values():
            nodes[row.file_path] = file_node(row.file_path, row.language, row.is_test)
    for key, node in nodes.items():
        node.fan_in, node.fan_out = fan_in.get(key, 0), fan_out.get(key, 0)
    ranked = sorted(nodes.values(), key=lambda n: (-(n.fan_in + n.fan_out), n.key))
    chosen = {n.key for n in ranked[:limit]}
    edges = [GraphEdge(id=f"{a}->{b}:DEPENDS_ON", source=a, target=b, type="DEPENDS_ON", count=count)
             for (a, b), count in sorted(weights.items()) if a in chosen and b in chosen]
    cycles = (repo.graph_stats or {}).get("import_cycles", [])
    return OverviewResponse(graph_commit_sha=repo.graph_commit_sha, graph_status=status_of(repo), level=level,
                            nodes=[n for n in ranked if n.key in chosen], edges=edges,
                            truncated=len(nodes) > limit, total_files=len(files), cycles=cycles[:10])


# ------------------------------------------------------------------ search

async def search(session: AsyncSession, repo: Repository, q: str, kind: Optional[str], offset: int,
                 limit: int) -> SearchResponse:
    """Files (path match) then symbols (name match); shortest matches first."""
    pattern = f"%{escape_like(q.lower())}%"
    window = offset + limit
    found: List[GraphNode] = []
    total = 0
    if kind in (None, "file"):
        where = and_(IndexedFile.repository_id == repo.id, IndexedFile.skip_reason.is_(None),
                     func.lower(IndexedFile.file_path).like(pattern, escape="\\"))
        total += (await session.execute(select(func.count()).select_from(IndexedFile).where(where))).scalar_one()
        rows = await session.execute(
            select(IndexedFile.file_path, IndexedFile.language, IndexedFile.is_test).where(where)
            .order_by(func.length(IndexedFile.file_path), IndexedFile.file_path).limit(window))
        found += [file_node(r.file_path, r.language, r.is_test) for r in rows]
    if kind != "file":
        where = and_(IndexedFile.repository_id == repo.id, func.lower(CodeSymbol.name).like(pattern, escape="\\"))
        if kind:
            where = and_(where, CodeSymbol.symbol_type == kind)
        total += (await session.execute(
            select(func.count()).select_from(CodeSymbol).join(IndexedFile, IndexedFile.id == CodeSymbol.file_id)
            .where(where))).scalar_one()
        if len(found) < window:
            rows = (await session.execute(
                select(*SYMBOL_COLUMNS, IndexedFile.file_path, IndexedFile.language, IndexedFile.is_test)
                .join(IndexedFile, IndexedFile.id == CodeSymbol.file_id).where(where)
                .order_by(func.length(CodeSymbol.name), CodeSymbol.name, IndexedFile.file_path)
                .limit(window - len(found)))).all()
            fan_in = await _caller_counts(session, repo.id, [r.id for r in rows])
            for r in rows:
                node = node_from_row(r.file_path, r, r.language, r.is_test)
                node.fan_in = fan_in.get(r.id, 0)
                found.append(node)
    return SearchResponse(graph_commit_sha=repo.graph_commit_sha, graph_status=status_of(repo),
                          items=found[offset:window], total=total, offset=offset, limit=limit)


async def _caller_counts(session: AsyncSession, repository_id: uuid.UUID, ids: List[uuid.UUID]) -> Dict:
    if not ids:
        return {}
    rows = await session.execute(
        select(Dependency.target_symbol_id, func.count())
        .where(Dependency.repository_id == repository_id, Dependency.target_symbol_id.in_(ids),
               Dependency.relationship_type == "CALLS", Dependency.resolution == "resolved")
        .group_by(Dependency.target_symbol_id))
    return dict(rows.all())


# ------------------------------------------------------------------ neighborhood

def _edge(source: str, target: str, kind: str, resolution: str, confidence: Optional[str] = None,
          line: Optional[int] = None, candidates=None) -> GraphEdge:
    return GraphEdge(id=f"{source}->{target}:{kind}", source=source, target=target, type=kind,
                     resolution=resolution, confidence=confidence, possible=resolution in POSSIBLE, line=line,
                     candidates=candidates)


def _merge_edge(edges: Dict[str, GraphEdge], edge: GraphEdge) -> None:
    existing = edges.get(edge.id)
    if existing is None:
        edges[edge.id] = edge
    else:
        existing.count += 1
        if existing.possible and not edge.possible:  # a confirmed call wins over a possible one
            existing.possible, existing.resolution, existing.confidence = False, edge.resolution, edge.confidence


async def neighborhood(session: AsyncSession, repo: Repository, center: Located, direction: str, depth: int,
                       types: Set[str], include_possible: bool,
                       max_nodes: int = MAX_NEIGHBORHOOD_NODES) -> SubgraphResponse:
    if center.symbol_id is None:
        return await _file_neighborhood(session, repo, center, direction, depth, types, include_possible, max_nodes)
    resolutions = allowed_resolutions(include_possible)
    nodes: Dict[str, GraphNode] = {center.node.key: center.node}
    ids: Dict[uuid.UUID, str] = {center.symbol_id: center.node.key}
    edges: Dict[str, GraphEdge] = {}
    frontier = {center.symbol_id}
    truncated = False
    seen_rows: Set[uuid.UUID] = set()  # a row reached from both ends is drawn once
    edge_types = [t for t in SYMBOL_EDGE_TYPES if t in types]
    for _ in range(depth):
        if not frontier or not edge_types:
            break
        reached: Set[uuid.UUID] = set()
        conditions = []
        if direction in ("down", "both"):
            conditions.append(Dependency.source_symbol_id.in_(list(frontier)))
        if direction in ("up", "both"):
            conditions.append(Dependency.target_symbol_id.in_(list(frontier)))
            if include_possible:
                conditions.append(and_(Dependency.resolution == "ambiguous",
                                       candidates_clause([ids[i] for i in frontier])))
        rows = (await session.execute(
            select(Dependency.id, Dependency.source_symbol_id, Dependency.target_symbol_id,
                   Dependency.relationship_type, Dependency.resolution, Dependency.confidence, Dependency.line,
                   Dependency.candidates)
            .where(Dependency.repository_id == repo.id, Dependency.relationship_type.in_(edge_types),
                   Dependency.resolution.in_(resolutions), or_(*conditions))
            .limit(MAX_LEVEL_ROWS + 1))).all()
        truncated |= len(rows) > MAX_LEVEL_ROWS
        rows = [r for r in rows if r.id not in seen_rows]
        seen_rows.update(r.id for r in rows)
        unknown = {r.source_symbol_id for r in rows} | {r.target_symbol_id for r in rows}
        unknown = {i for i in unknown if i is not None and i not in ids}
        ambiguous_keys = {k for r in rows if r.resolution == "ambiguous" for k in (r.candidates or [])}
        found = await _symbol_nodes(session, repo.id, unknown)
        lookup = {node.key: node for node in found.values()}
        if ambiguous_keys - set(nodes):
            lookup.update(await _symbols_by_keys(session, repo.id, ambiguous_keys - set(nodes)))
        frontier_keys = {ids[i] for i in frontier}
        for r in rows:
            source = ids.get(r.source_symbol_id) or (found[r.source_symbol_id].key
                                                     if r.source_symbol_id in found else None)
            if source is None:
                continue
            if r.resolution == "ambiguous":
                targets = list(r.candidates or [])
                if source not in frontier_keys:  # incoming: only the candidates being expanded
                    targets = [k for k in targets if k in frontier_keys]
            elif r.target_symbol_id in ids:
                targets = [ids[r.target_symbol_id]]
            elif r.target_symbol_id in found:
                targets = [found[r.target_symbol_id].key]
            else:
                targets = []
            for target in targets:
                for key in (source, target):
                    if key not in nodes and key in lookup:
                        if len(nodes) >= max_nodes:
                            truncated = True
                            continue
                        nodes[key] = lookup[key]
                if source in nodes and target in nodes:
                    _merge_edge(edges, _edge(source, target, r.relationship_type, r.resolution, r.confidence,
                                             r.line, r.candidates if r.resolution == "ambiguous" else None))
        # Confirmed / inferred neighbours are expanded further; ambiguous candidates are not.
        for symbol_id, node in found.items():
            if node.key in nodes and symbol_id not in ids:
                ids[symbol_id] = node.key
                reached.add(symbol_id)
        frontier = reached
    if "CONTAINS" in types:
        await _add_contains(session, repo, center, nodes, edges, max_nodes)
    hidden = await _hidden_counts(session, repo.id, Dependency.source_symbol_id == center.symbol_id,
                                  include_possible)
    return SubgraphResponse(graph_commit_sha=repo.graph_commit_sha, graph_status=status_of(repo),
                            center=center.node.key, nodes=list(nodes.values()), edges=list(edges.values()),
                            truncated=truncated, hidden=hidden)


async def _add_contains(session: AsyncSession, repo: Repository, center: Located, nodes: Dict[str, GraphNode],
                        edges: Dict[str, GraphEdge], max_nodes: int) -> None:
    path = center.node.file_path
    file_key = path
    if file_key not in nodes and len(nodes) < max_nodes:
        nodes[file_key] = file_node(path, center.node.language, center.node.is_test)
    qualified = center.node.qualified_name
    parent_q = center.parent
    wanted = [CodeSymbol.parent_name == qualified]
    if parent_q:
        wanted.append(CodeSymbol.qualified_name == parent_q)
    rows = (await session.execute(
        select(*SYMBOL_COLUMNS).where(CodeSymbol.file_id == center.file_id, or_(*wanted))
        .order_by(CodeSymbol.start_line).limit(40))).all()
    for row in rows:
        node = node_from_row(path, row, center.node.language, center.node.is_test)
        if node.key not in nodes:
            if len(nodes) >= max_nodes:
                return
            nodes[node.key] = node
        if row.qualified_name == parent_q:
            _merge_edge(edges, _edge(node.key, center.node.key, "CONTAINS", "resolved", "high"))
        else:
            _merge_edge(edges, _edge(center.node.key, node.key, "CONTAINS", "resolved", "high"))
    top = parent_q.split(".")[0] if parent_q else qualified
    top_key = f"{path}::{top}"
    if top_key in nodes and file_key in nodes:
        _merge_edge(edges, _edge(file_key, top_key, "CONTAINS", "resolved", "high"))


async def _hidden_counts(session: AsyncSession, repository_id: uuid.UUID, where, include_possible: bool) -> Dict:
    states = HIDDEN + (() if include_possible else POSSIBLE)
    rows = await session.execute(
        select(Dependency.resolution, func.count())
        .where(Dependency.repository_id == repository_id, Dependency.relationship_type.in_(SYMBOL_EDGE_TYPES),
               Dependency.resolution.in_(states), where)
        .group_by(Dependency.resolution))
    return dict(rows.all())


async def _file_neighborhood(session: AsyncSession, repo: Repository, center: Located, direction: str,
                             depth: int, types: Set[str], include_possible: bool,
                             max_nodes: int) -> SubgraphResponse:
    resolutions = allowed_resolutions(include_possible)
    edge_types = [t for t in FILE_EDGE_TYPES if t in types]
    nodes: Dict[str, GraphNode] = {center.node.key: center.node}
    by_id: Dict[uuid.UUID, str] = {center.file_id: center.node.key}
    edges: Dict[str, GraphEdge] = {}
    frontier = {center.file_id}
    truncated = False
    seen_groups: Set[tuple] = set()  # a group reached from both ends is counted once
    for _ in range(depth):
        if not frontier or not edge_types:
            break
        conditions = []
        if direction in ("down", "both"):
            conditions.append(Dependency.source_file_id.in_(list(frontier)))
        if direction in ("up", "both"):
            conditions.append(Dependency.target_file_id.in_(list(frontier)))
        rows = (await session.execute(
            select(Dependency.source_file_id, Dependency.target_file_id, Dependency.relationship_type,
                   Dependency.resolution, func.count().label("n"))
            .where(Dependency.repository_id == repo.id, Dependency.relationship_type.in_(edge_types),
                   Dependency.resolution.in_(resolutions), Dependency.target_file_id.is_not(None),
                   Dependency.source_file_id != Dependency.target_file_id, or_(*conditions))
            .group_by(Dependency.source_file_id, Dependency.target_file_id, Dependency.relationship_type,
                      Dependency.resolution)
            .limit(MAX_LEVEL_ROWS + 1))).all()
        truncated |= len(rows) > MAX_LEVEL_ROWS
        unknown = {i for r in rows for i in (r.source_file_id, r.target_file_id) if i not in by_id}
        info = {}
        for batch in _batched(list(unknown)):
            for f in await session.execute(
                    select(IndexedFile.id, IndexedFile.file_path, IndexedFile.language, IndexedFile.is_test)
                    .where(IndexedFile.repository_id == repo.id, IndexedFile.id.in_(list(batch)))):
                info[f.id] = f
        reached: Set[uuid.UUID] = set()
        for r in rows:
            for file_id in (r.source_file_id, r.target_file_id):
                if file_id not in by_id and file_id in info:
                    if len(nodes) >= max_nodes:
                        truncated = True
                        continue
                    f = info[file_id]
                    nodes[f.file_path] = file_node(f.file_path, f.language, f.is_test)
                    by_id[file_id] = f.file_path
                    reached.add(file_id)
            group = (r.source_file_id, r.target_file_id, r.relationship_type, r.resolution)
            if r.source_file_id in by_id and r.target_file_id in by_id and group not in seen_groups:
                seen_groups.add(group)
                edge = _edge(by_id[r.source_file_id], by_id[r.target_file_id], r.relationship_type, r.resolution)
                edge.count = r.n
                existing = edges.get(edge.id)
                if existing is None:
                    edges[edge.id] = edge
                else:
                    existing.count += r.n
                    if existing.possible and not edge.possible:
                        existing.possible, existing.resolution = False, edge.resolution
        frontier = reached
    if "CONTAINS" in types:
        rows = (await session.execute(
            select(*SYMBOL_COLUMNS).where(CodeSymbol.file_id == center.file_id, CodeSymbol.parent_name.is_(None))
            .order_by(CodeSymbol.start_line).limit(40))).all()
        for row in rows:
            if len(nodes) >= max_nodes:
                truncated = True
                break
            node = node_from_row(center.node.file_path, row, center.node.language, center.node.is_test)
            nodes[node.key] = node
            _merge_edge(edges, _edge(center.node.key, node.key, "CONTAINS", "resolved", "high"))
    hidden = await _hidden_counts(session, repo.id, Dependency.source_file_id == center.file_id, include_possible)
    return SubgraphResponse(graph_commit_sha=repo.graph_commit_sha, graph_status=status_of(repo),
                            center=center.node.key, nodes=list(nodes.values()), edges=list(edges.values()),
                            truncated=truncated, hidden=hidden)


# ------------------------------------------------------------------ callers / callees

async def callers(session: AsyncSession, repo: Repository, target: Located, include_possible: bool,
                  offset: int, limit: int) -> RelationsResponse:
    if target.symbol_id is None:
        raise GraphNotFound("Callers need a symbol (qualified_name)")
    resolutions = allowed_resolutions(include_possible)
    ids = [target.symbol_id]
    # A constructor is reached through calls / instantiations of its class.
    if target.name in ("__init__", "constructor") and target.parent:
        parent = (await session.execute(select(CodeSymbol.id).where(
            CodeSymbol.file_id == target.file_id, CodeSymbol.qualified_name == target.parent))).scalar()
        if parent is not None:
            ids.append(parent)
    conditions = [Dependency.target_symbol_id.in_(ids)]
    if include_possible:
        conditions.append(and_(Dependency.resolution == "ambiguous", candidates_clause([target.node.key])))
    where = and_(Dependency.repository_id == repo.id, Dependency.relationship_type.in_(("CALLS",)),
                 Dependency.resolution.in_(resolutions), or_(*conditions))
    total = (await session.execute(select(func.count()).select_from(Dependency).where(where))).scalar_one()
    source_file = aliased(IndexedFile)
    rows = (await session.execute(
        select(Dependency.source_symbol_id, Dependency.resolution, Dependency.confidence, Dependency.call_form,
               Dependency.line, Dependency.source_column, Dependency.target_name, Dependency.candidates,
               source_file.file_path, source_file.language, source_file.is_test)
        .join(source_file, source_file.id == Dependency.source_file_id).where(where)
        .order_by(source_file.file_path, Dependency.line).offset(offset).limit(limit))).all()
    symbols = await _symbol_nodes(session, repo.id, [r.source_symbol_id for r in rows])
    items = []
    for r in rows:
        node = symbols.get(r.source_symbol_id) or file_node(r.file_path, r.language, r.is_test)
        items.append(Relation(node=node, target_name=r.target_name, relationship="CALLS", resolution=r.resolution,
                              confidence=r.confidence, possible=r.resolution in POSSIBLE, call_form=r.call_form,
                              file_path=r.file_path, line=r.line, column=r.source_column,
                              candidates=r.candidates if r.resolution == "ambiguous" else None))
    return RelationsResponse(graph_commit_sha=repo.graph_commit_sha, graph_status=status_of(repo),
                             node=target.node, items=items, total=total, offset=offset, limit=limit)


async def callees(session: AsyncSession, repo: Repository, source: Located, offset: int,
                  limit: int) -> RelationsResponse:
    if source.symbol_id is not None:
        owner = Dependency.source_symbol_id == source.symbol_id
    else:  # module-level code of the file
        owner = and_(Dependency.source_file_id == source.file_id, Dependency.source_symbol_id.is_(None))
    where = and_(Dependency.repository_id == repo.id, Dependency.relationship_type == "CALLS", owner)
    total = (await session.execute(select(func.count()).select_from(Dependency).where(where))).scalar_one()
    rows = (await session.execute(
        select(Dependency.target_symbol_id, Dependency.resolution, Dependency.confidence, Dependency.call_form,
               Dependency.line, Dependency.source_column, Dependency.target_name, Dependency.candidates,
               Dependency.target_path)
        .where(where).order_by(Dependency.line, Dependency.source_column).offset(offset).limit(limit))).all()
    symbols = await _symbol_nodes(session, repo.id, [r.target_symbol_id for r in rows])
    items = [Relation(node=symbols.get(r.target_symbol_id), target_name=r.target_name, relationship="CALLS",
                      resolution=r.resolution, confidence=r.confidence, possible=r.resolution in POSSIBLE,
                      call_form=r.call_form, file_path=source.node.file_path, line=r.line, column=r.source_column,
                      candidates=r.candidates if r.resolution == "ambiguous" else None)
             for r in rows]
    return RelationsResponse(graph_commit_sha=repo.graph_commit_sha, graph_status=status_of(repo),
                             node=source.node, items=items, total=total, offset=offset, limit=limit)


async def dependents(session: AsyncSession, repo: Repository, target: Located, depth: int, offset: int,
                     limit: int) -> RelationsResponse:
    """Files depending on ``target``'s file (imports, re-exports, calls, inheritance), level by level."""
    seen: Dict[uuid.UUID, Relation] = {}
    frontier = {target.file_id}
    paths: Dict[uuid.UUID, str] = {target.file_id: target.node.file_path}
    truncated = False
    for level in range(1, depth + 1):
        if not frontier:
            break
        rows = (await session.execute(
            select(Dependency.source_file_id, Dependency.target_file_id, Dependency.relationship_type,
                   func.min(Dependency.line).label("line"), IndexedFile.file_path, IndexedFile.language,
                   IndexedFile.is_test)
            .join(IndexedFile, IndexedFile.id == Dependency.source_file_id)
            .where(Dependency.repository_id == repo.id, Dependency.relationship_type.in_(FILE_EDGE_TYPES),
                   Dependency.resolution == "resolved", Dependency.target_file_id.in_(list(frontier)),
                   Dependency.source_file_id != Dependency.target_file_id)
            .group_by(Dependency.source_file_id, Dependency.target_file_id, Dependency.relationship_type,
                      IndexedFile.file_path, IndexedFile.language, IndexedFile.is_test)
            .order_by(IndexedFile.file_path).limit(MAX_LEVEL_ROWS + 1))).all()
        truncated |= len(rows) > MAX_LEVEL_ROWS
        nxt = set()
        for r in rows:
            if r.source_file_id in seen or r.source_file_id == target.file_id:
                continue
            paths[r.source_file_id] = r.file_path
            via = paths.get(r.target_file_id, "")
            seen[r.source_file_id] = Relation(
                node=file_node(r.file_path, r.language, r.is_test), relationship=r.relationship_type,
                resolution="resolved", confidence="high", file_path=r.file_path, line=r.line, depth=level,
                explanation=(f"{r.file_path} {_VERB.get(r.relationship_type, 'depends on')} {via}"
                             + ("" if level == 1 else f" (indirect, depth {level})")))
            nxt.add(r.source_file_id)
        frontier = nxt
    items = sorted(seen.values(), key=lambda r: (r.depth, r.file_path or ""))
    return RelationsResponse(graph_commit_sha=repo.graph_commit_sha, graph_status=status_of(repo),
                             node=target.node, items=items[offset:offset + limit], total=len(items),
                             offset=offset, limit=limit, truncated=truncated)


_VERB = {"IMPORTS": "imports", "REEXPORTS": "re-exports", "CALLS": "calls code in",
         "INHERITS": "extends a class in", "IMPLEMENTS": "implements an interface in"}


# ------------------------------------------------------------------ unresolved

async def unresolved(session: AsyncSession, repo: Repository, file: Optional[Located], states: Sequence[str],
                     offset: int, limit: int) -> UnresolvedResponse:
    base = [Dependency.repository_id == repo.id, Dependency.relationship_type.in_(SYMBOL_EDGE_TYPES)]
    if file is not None:
        base.append(Dependency.source_file_id == file.file_id)
    counts = dict((await session.execute(
        select(Dependency.resolution, func.count()).where(*base, Dependency.resolution.in_(HIDDEN + POSSIBLE))
        .group_by(Dependency.resolution))).all())
    where = and_(*base, Dependency.resolution.in_(list(states)))
    total = (await session.execute(select(func.count()).select_from(Dependency).where(where))).scalar_one()
    rows = (await session.execute(
        select(IndexedFile.file_path, Dependency.source_name, Dependency.target_name, Dependency.relationship_type,
               Dependency.resolution, Dependency.call_form, Dependency.line, Dependency.source_column,
               Dependency.candidates, Dependency.target_path)
        .join(IndexedFile, IndexedFile.id == Dependency.source_file_id).where(where)
        .order_by(IndexedFile.file_path, Dependency.line).offset(offset).limit(limit))).all()
    items = [UnresolvedItem(file_path=r.file_path, caller=r.source_name, target_name=r.target_name,
                            relationship=r.relationship_type, resolution=r.resolution, call_form=r.call_form,
                            line=r.line, column=r.source_column, candidates=r.candidates, target_path=r.target_path)
             for r in rows]
    return UnresolvedResponse(graph_commit_sha=repo.graph_commit_sha, graph_status=status_of(repo), items=items,
                              total=total, counts=counts, offset=offset, limit=limit)
