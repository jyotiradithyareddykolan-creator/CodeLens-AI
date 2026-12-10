"""Graph maintenance inside the indexing snapshot transaction (Phase 6, M2).

``apply_snapshot`` (``app.indexing.store``) inserts raw graph rows for every new or
changed file (``graph_rows``) and then calls ``update_graph``, in the same transaction
as the rest of the snapshot. The graph therefore always belongs to exactly the indexed
commit; if anything fails the whole snapshot (graph included) rolls back.

Resolution is incremental: only call sites whose answer can change are re-resolved -
sites in new/changed files, in files that import the touched files (transitively, to
follow re-exports), in subclasses of touched classes, sites that lost their target,
and unresolved/possible sites whose name matches a symbol that appeared or vanished.
Above ``INCREMENTAL_THRESHOLD`` of the repository, or when the resolver changed,
everything is re-resolved.
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Set

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.graph.resolver import RepoModel, Resolution, file_cycles, resolve_base, resolve_call
from app.indexing.parsing import ParseResult
from app.models import CodeSymbol, Dependency, IndexedFile, Repository

logger = logging.getLogger(__name__)

# Bump EXTRACTION_VERSION when extraction changes (stored snapshots need a re-parse:
# graph_status becomes needs_rebuild). Bump RESOLVER_VERSION when only resolution
# changes (the next snapshot re-resolves every row).
EXTRACTION_VERSION = 1
RESOLVER_VERSION = 2  # 2: method calls on expression receivers are inferred
INCREMENTAL_THRESHOLD = 0.4
IMPORTER_CLOSURE_DEPTH = 5
MAX_EXPORTS_PER_FILE = 500
GRAPH_EDGE_TYPES = ("CALLS", "INHERITS", "IMPLEMENTS", "REEXPORTS")
CALL_TYPES = ("CALLS",)
HERITAGE_TYPES = ("INHERITS", "IMPLEMENTS")
_BATCH = 500
_RESOLUTION_COLUMNS = ("resolution", "confidence", "target_symbol_id", "target_file_id", "target_path",
                       "target_qualified_name", "candidates")


def _batched(items: Sequence, size: int = _BATCH) -> Iterable[Sequence]:
    items = list(items)
    for start in range(0, len(items), size):
        yield items[start:start + size]


def export_map_for(parse: ParseResult) -> Optional[list]:
    if not parse.exports:
        return None
    return [{"name": e.name[:255], "local": e.local_name and e.local_name[:255], "kind": e.kind,
             "source": e.source and e.source[:512]} for e in parse.exports[:MAX_EXPORTS_PER_FILE]]


def graph_rows(repository_id: uuid.UUID, file_id: uuid.UUID, is_test: bool, parse: ParseResult,
               symbol_ids: Dict[str, uuid.UUID]) -> List[dict]:
    """Unresolved graph rows for one parsed file (resolution happens in ``update_graph``)."""
    rows: List[dict] = []
    base = {"repository_id": repository_id, "source_file_id": file_id, "is_test_source": is_test}
    for site in parse.calls:
        rows.append({
            **base, "id": uuid.uuid4(), "relationship_type": "CALLS",
            "source_symbol_id": symbol_ids.get(site.caller) if site.caller else None,
            "source_name": (site.caller or "<module>")[:255], "target_name": site.callee[:512],
            "imported_name": site.binding and site.binding[:255], "line": site.line, "source_column": site.column,
            "call_form": site.form, "resolution": "dynamic" if site.dynamic else "unresolved",
            "site_info": {k: v for k, v in (("name", site.name), ("receiver", site.receiver),
                                            ("receiver_type", site.receiver_type), ("argument", site.argument))
                          if v},
        })
    for heritage in parse.heritage:
        rows.append({
            **base, "id": uuid.uuid4(),
            "relationship_type": "IMPLEMENTS" if heritage.kind == "implements" else "INHERITS",
            "source_symbol_id": symbol_ids.get(heritage.symbol), "source_name": heritage.symbol[:255],
            "target_name": heritage.base[:512], "line": heritage.line, "source_column": heritage.column,
            "resolution": "unresolved",
        })
    for export in parse.exports:
        if export.kind not in ("reexport", "reexport_all") or not export.source:
            continue
        rows.append({
            **base, "id": uuid.uuid4(), "relationship_type": "REEXPORTS", "source_name": export.name[:255],
            "target_name": export.source[:512], "imported_name": (export.local_name or "*")[:255],
            "line": export.line, "resolution": "unresolved",
        })
    return rows


async def load_model(session: AsyncSession, repository_id: uuid.UUID) -> RepoModel:
    model = RepoModel()
    files = await session.execute(
        select(IndexedFile.id, IndexedFile.file_path, IndexedFile.language, IndexedFile.is_test,
               IndexedFile.export_map)
        .where(IndexedFile.repository_id == repository_id, IndexedFile.skip_reason.is_(None))
    )
    for row in files:
        model.add_file(row.id, row.file_path, row.language, row.is_test, row.export_map)
    symbols = await session.execute(
        select(CodeSymbol.id, CodeSymbol.file_id, CodeSymbol.name, CodeSymbol.qualified_name,
               CodeSymbol.symbol_type, CodeSymbol.parent_name, CodeSymbol.is_exported)
        .where(CodeSymbol.repository_id == repository_id)
        .order_by(CodeSymbol.file_id, CodeSymbol.start_byte)
    )
    for row in symbols:
        model.add_symbol(row.id, row.file_id, row.name, row.qualified_name, row.symbol_type, row.parent_name,
                         row.is_exported)
    links = await session.execute(
        select(Dependency.source_file_id, Dependency.relationship_type, Dependency.source_name,
               Dependency.target_name, Dependency.imported_name, Dependency.target_path)
        .where(Dependency.repository_id == repository_id,
               Dependency.relationship_type.in_(("IMPORTS", "REEXPORTS")))
    )
    for row in links:
        if row.relationship_type == "IMPORTS":
            model.add_import(row.source_file_id, row.source_name, row.target_name, row.imported_name,
                             row.target_path)
        else:
            model.add_reexport(row.source_file_id, row.source_name, row.target_name, row.imported_name,
                               row.target_path)
    model.finish()
    return model


def _changed(row, new: dict) -> Optional[dict]:
    current = {column: getattr(row, column) for column in _RESOLUTION_COLUMNS}
    if all(current[c] == new[c] for c in _RESOLUTION_COLUMNS):
        return None
    return {"id": row.id, **new}


async def _apply_updates(session: AsyncSession, updates: List[dict]) -> None:
    for batch in _batched(updates, 1000):
        await session.execute(update(Dependency), list(batch))


async def _resolve_heritage(session: AsyncSession, repository_id: uuid.UUID, model: RepoModel) -> Set[object]:
    """Re-resolve every base (cheap) and fill ``model.bases``. Returns files whose bases changed."""
    rows = (await session.execute(
        select(Dependency.id, Dependency.source_file_id, Dependency.source_name, Dependency.target_name,
               Dependency.relationship_type, *[getattr(Dependency, c) for c in _RESOLUTION_COLUMNS])
        .where(Dependency.repository_id == repository_id, Dependency.relationship_type.in_(HERITAGE_TYPES))
    )).all()
    updates: List[dict] = []
    changed_files: Set[object] = set()
    for row in rows:
        file = model.files_by_id.get(row.source_file_id)
        if file is None:
            continue
        result = resolve_base(model, file, row.source_name, row.target_name)
        cls = file.symbols.get(row.source_name)
        if row.relationship_type == "INHERITS" and result.target is not None and cls is not None:
            model.bases.setdefault(cls.key, []).append(result.target)
        elif row.relationship_type == "INHERITS" and result.resolution == "external" and cls is not None:
            model.external_bases.add(cls.key)
        change = _changed(row, result.columns(model))
        if change is not None:
            updates.append(change)
            changed_files.add(row.source_file_id)
    await _apply_updates(session, updates)
    return changed_files


def _subclass_files(model: RepoModel, touched_paths: Set[str]) -> Set[object]:
    """Files declaring (transitive) subclasses of classes in ``touched_paths``."""
    children: Dict[str, List[str]] = {}
    for cls_key, bases in model.bases.items():
        for base in bases:
            children.setdefault(base.key, []).append(cls_key)
    frontier = [key for key in children if key.split("::", 1)[0] in touched_paths]
    seen: Set[str] = set()
    while frontier:
        key = frontier.pop()
        for child in children.get(key, []):
            if child not in seen:
                seen.add(child)
                frontier.append(child)
    return {model.files[key.split("::", 1)[0]].id for key in seen if key.split("::", 1)[0] in model.files}


def _importer_closure(model: RepoModel, touched_paths: Set[str]) -> Set[object]:
    importers: Dict[str, Set[str]] = {}
    for file in model.files.values():
        for rec in list(file.bindings.values()) + list(file.modules.values()) + file.stars + file.reexports:
            if rec.target_path:
                importers.setdefault(rec.target_path, set()).add(file.path)
    found: Set[str] = set()
    frontier = set(touched_paths)
    for _ in range(IMPORTER_CLOSURE_DEPTH):
        nxt = set()
        for path in frontier:
            for importer in importers.get(path, ()):
                if importer not in found:
                    found.add(importer)
                    nxt.add(importer)
        if not nxt:
            break
        frontier = nxt
    return {model.files[p].id for p in found if p in model.files}


async def _call_rows(session: AsyncSession, repository_id: uuid.UUID, *conditions):
    columns = (Dependency.id, Dependency.source_file_id, Dependency.source_name, Dependency.target_name,
               Dependency.call_form, Dependency.site_info, *[getattr(Dependency, c) for c in _RESOLUTION_COLUMNS])
    statement = select(*columns).where(Dependency.repository_id == repository_id,
                                       Dependency.relationship_type.in_(CALL_TYPES), *conditions)
    return (await session.execute(statement)).all()


async def update_graph(
    session: AsyncSession,
    repository_id: uuid.UUID,
    commit_sha: str,
    *,
    touched_paths: Set[str],
    new_file_ids: Set[object],
    importer_file_ids: Set[object],
    changed_names: Set[str],
    all_files_parsed: bool,
    truncated_files: int = 0,
) -> dict:
    """Resolve the graph for the snapshot at ``commit_sha``. Does not commit."""
    repo = await session.get(Repository, repository_id)
    previous_stats = repo.graph_stats or {}
    model = await load_model(session, repository_id)
    heritage_changed = await _resolve_heritage(session, repository_id, model)

    full = (all_files_parsed or previous_stats.get("resolver_version") != RESOLVER_VERSION
            or repo.graph_commit_sha is None)
    scope_files: Set[object] = set()
    if not full:
        scope_files = (set(new_file_ids) | set(importer_file_ids) | heritage_changed
                       | _importer_closure(model, touched_paths) | _subclass_files(model, touched_paths))
        heritage_paths = {model.files_by_id[f].path for f in heritage_changed if f in model.files_by_id}
        scope_files |= _subclass_files(model, heritage_paths)
        if len(scope_files) > INCREMENTAL_THRESHOLD * max(1, len(model.files)):
            full = True

    if full:
        rows = await _call_rows(session, repository_id)
    else:
        by_id = {}
        for batch in _batched(sorted(scope_files, key=str)):
            for row in await _call_rows(session, repository_id, Dependency.source_file_id.in_(list(batch))):
                by_id[row.id] = row
        # Sites that lost their target (symbol rows replaced or removed).
        for row in await _call_rows(session, repository_id, Dependency.resolution.in_(("resolved", "inferred")),
                                    Dependency.target_symbol_id.is_(None)):
            by_id[row.id] = row
        # Unresolved / possible sites whose name appeared or vanished in this snapshot.
        if changed_names:
            for row in await _call_rows(session, repository_id,
                                        Dependency.resolution.in_(("unresolved", "ambiguous", "inferred"))):
                name = (row.site_info or {}).get("name") or row.target_name.rsplit(".", 1)[-1]
                if name in changed_names:
                    by_id[row.id] = row
        rows = list(by_id.values())

    updates: List[dict] = []
    for row in rows:
        file = model.files_by_id.get(row.source_file_id)
        if file is None:
            continue
        caller = None if row.source_name == "<module>" else row.source_name
        result: Resolution = resolve_call(model, file, caller, row.target_name, row.call_form or "call", row.site_info)
        change = _changed(row, result.columns(model))
        if change is not None:
            updates.append(change)
    await _apply_updates(session, updates)

    if all_files_parsed:
        status, version = "ready", EXTRACTION_VERSION
    elif repo.graph_status == "ready" and repo.graph_version == EXTRACTION_VERSION:
        status, version = "ready", EXTRACTION_VERSION
    else:
        # Files indexed before this extraction version have no stored call sites.
        status, version = "needs_rebuild", repo.graph_version
    stats = await compute_stats(session, repository_id, model)
    stats.update({
        "resolver_version": RESOLVER_VERSION, "extraction_version": EXTRACTION_VERSION,
        "mode": "full" if full else "incremental", "sites_resolved_this_build": len(rows),
        "rows_changed_this_build": len(updates),
        "files_with_truncated_calls": truncated_files + (0 if all_files_parsed else
                                                         int(previous_stats.get("files_with_truncated_calls", 0))),
    })
    repo.graph_status = status
    repo.graph_version = version
    repo.graph_commit_sha = commit_sha
    repo.graph_built_at = datetime.now(timezone.utc)
    repo.graph_stats = stats
    await session.flush()
    return stats


async def compute_stats(session: AsyncSession, repository_id: uuid.UUID, model: RepoModel) -> dict:
    counts = (await session.execute(
        select(Dependency.relationship_type, Dependency.resolution, func.count())
        .where(Dependency.repository_id == repository_id)
        .group_by(Dependency.relationship_type, Dependency.resolution)
    )).all()
    edges: Dict[str, Dict[str, int]] = {}
    for kind, resolution, count in counts:
        edges.setdefault(kind, {})[resolution] = count
    import_edges = [(f.path, rec.target_path) for f in model.files.values()
                    for rec in list(f.bindings.values()) + list(f.modules.values()) + f.stars + f.reexports
                    if rec.target_path]
    fan_in = (await session.execute(
        select(IndexedFile.file_path, func.count(func.distinct(Dependency.source_file_id)).label("n"))
        .join(IndexedFile, IndexedFile.id == Dependency.target_file_id)
        .where(Dependency.repository_id == repository_id, Dependency.resolution == "resolved",
               Dependency.source_file_id != Dependency.target_file_id)
        .group_by(IndexedFile.file_path)
        .order_by(func.count(func.distinct(Dependency.source_file_id)).desc(), IndexedFile.file_path)
        .limit(10)
    )).all()
    return {
        "files": len(model.files),
        "symbols": len(model.symbols_by_id),
        "test_files": sum(1 for f in model.files.values() if f.is_test),
        "edges": edges,
        "import_cycles": file_cycles(import_edges),
        "central_files": [{"file_path": path, "dependents": n} for path, n in fan_in],
    }
