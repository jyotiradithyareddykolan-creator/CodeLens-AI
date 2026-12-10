"""Static resolution of call sites and bases against the indexed repository (Phase 6, M2).

Pure Python over an in-memory model of one repository snapshot: files, symbols,
import bindings, export tables and re-exports, all loaded from the database. Nothing
is executed and no source is re-read.

Each call site or base gets one of these states:

* ``resolved``   - a concrete target found through scope, imports, exports, ``self``/``this``,
                   ``super`` or a constructor assigned in the same scope;
* ``inferred``   - the receiver's type is unknown, but exactly one repository class has a
                   method of that name (a *possible* relationship, never a confirmed one);
* ``ambiguous``  - several repository targets are possible (candidates are listed);
* ``external``   - the name comes from outside the repository (package, builtin);
* ``unresolved`` - no valid resolution path;
* ``dynamic``    - ``getattr``, ``importlib.import_module``, ``import(x)``, ``obj[k]()``.

A bare name is never matched to a same-named function in another module without an
import (or star import) that leads there.
"""

import builtins
import posixpath
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from app.indexing.dependencies import PathIndex, resolve_import

MAX_LOOKUP_DEPTH = 8
MAX_CANDIDATES = 5
MAX_MRO_DEPTH = 12

PY_BUILTINS = frozenset(name for name in dir(builtins) if not name.startswith("_")) | {"__import__"}
JS_GLOBALS = frozenset({
    "console", "JSON", "Math", "Object", "Array", "Promise", "String", "Number", "Boolean", "Date", "Error",
    "TypeError", "RangeError", "Map", "Set", "WeakMap", "WeakSet", "Symbol", "RegExp", "BigInt", "Intl",
    "parseInt", "parseFloat", "isNaN", "isFinite", "setTimeout", "clearTimeout", "setInterval", "clearInterval",
    "requestAnimationFrame", "queueMicrotask", "structuredClone", "fetch", "window", "document", "navigator",
    "localStorage", "sessionStorage", "process", "Buffer", "globalThis", "encodeURIComponent",
    "decodeURIComponent", "encodeURI", "decodeURI", "alert", "confirm", "URL", "URLSearchParams", "FormData",
    "AbortController", "Response", "Request", "Headers", "Blob", "File", "Event", "CustomEvent", "describe",
    "it", "test", "expect", "beforeEach", "afterEach", "beforeAll", "afterAll", "vi", "jest", "Reflect", "Proxy",
})
# Method names too generic to infer a target from the name alone.
GENERIC_METHODS = frozenset({
    "get", "set", "add", "append", "extend", "update", "pop", "remove", "clear", "copy", "items", "keys",
    "values", "join", "split", "strip", "format", "replace", "lower", "upper", "startswith", "endswith", "find",
    "index", "count", "sort", "map", "filter", "reduce", "forEach", "push", "slice", "splice", "then", "catch",
    "finally", "toString", "valueOf", "close", "open", "read", "write", "send", "run", "execute", "call", "apply",
    "bind", "emit", "on", "off", "log", "info", "debug", "warning", "warn", "error", "exception", "save", "delete",
    "create", "commit", "flush", "refresh", "query", "all", "first", "one", "scalar", "scalars", "json", "text",
    "encode", "decode", "load", "dump", "loads", "dumps", "next", "has", "includes", "indexOf", "concat", "trim",
    "match", "test", "exec", "parse", "stringify", "assign", "entries", "fetch", "post", "put", "patch", "head",
    "sleep", "wait", "start", "stop", "reset", "init", "setup", "process", "handle", "render", "list", "length",
    "size", "result", "results", "value", "data", "invoke", "dispatch", "subscribe", "unsubscribe", "resolve",
    "reject", "is_valid", "validate", "connect", "disconnect", "execute_many", "fetchall", "fetchone", "lstrip",
    "rstrip", "isdigit", "setdefault", "discard", "group", "groups", "search", "sub", "findall",
})
TYPE_KINDS = frozenset({"class", "interface"})
CALLABLE_KINDS = frozenset({"function", "method", "class"})


@dataclass
class SymRec:
    id: object
    file_path: str
    name: str
    qualified_name: str
    kind: str
    parent: Optional[str]
    is_exported: bool = False

    @property
    def key(self) -> str:
        return f"{self.file_path}::{self.qualified_name}"


@dataclass
class ImportRec:
    local: str
    module: str
    imported: Optional[str]
    target_path: Optional[str]


@dataclass
class FileRec:
    id: object
    path: str
    language: str
    is_test: bool = False
    export_map: List[dict] = field(default_factory=list)
    symbols: Dict[str, SymRec] = field(default_factory=dict)  # qualified name -> symbol
    top: Dict[str, SymRec] = field(default_factory=dict)  # top-level name -> symbol
    bindings: Dict[str, ImportRec] = field(default_factory=dict)  # local name -> import
    modules: Dict[str, ImportRec] = field(default_factory=dict)  # Python `import a.b` -> import
    stars: List[ImportRec] = field(default_factory=list)  # Python `from m import *`
    reexports: List[ImportRec] = field(default_factory=list)  # JS `export ... from` (local=public name)

    @property
    def python(self) -> bool:
        return self.language == "python"


@dataclass
class Resolution:
    resolution: str
    confidence: Optional[str] = None
    target: Optional[SymRec] = None
    target_path: Optional[str] = None
    candidates: Optional[List[str]] = None

    def columns(self, model: "RepoModel") -> dict:
        target_file = model.files.get(self.target.file_path) if self.target else None
        path = self.target.file_path if self.target else self.target_path
        file_id = target_file.id if target_file else (model.files[path].id if path in model.files else None)
        return {
            "resolution": self.resolution,
            "confidence": self.confidence,
            "target_symbol_id": self.target.id if self.target else None,
            "target_file_id": file_id,
            "target_path": path,
            "target_qualified_name": self.target.qualified_name if self.target else None,
            "candidates": self.candidates,
        }


# Objects a name can denote while resolving.
@dataclass(frozen=True)
class _Module:
    file: FileRec


@dataclass(frozen=True)
class _External:
    text: str


_UNRESOLVED = None


class RepoModel:
    """One repository snapshot: files, symbols, imports, exports and class bases."""

    def __init__(self):
        self.files: Dict[str, FileRec] = {}
        self.files_by_id: Dict[object, FileRec] = {}
        self.symbols_by_id: Dict[object, SymRec] = {}
        self.methods_by_name: Dict[str, List[SymRec]] = {}
        # class key -> resolved base classes (INHERITS edges only; interfaces carry no code)
        self.bases: Dict[str, List[SymRec]] = {}
        self.external_bases: Set[str] = set()  # classes with a base outside the repository
        self.path_index: Optional[PathIndex] = None

    # ----------------------------------------------------------------- loading

    def add_file(self, id, path: str, language: str, is_test: bool, export_map: Optional[list]) -> FileRec:
        rec = FileRec(id=id, path=path, language=language, is_test=is_test, export_map=list(export_map or []))
        self.files[path] = rec
        self.files_by_id[id] = rec
        return rec

    def add_symbol(self, id, file_id, name: str, qualified_name: Optional[str], kind: str,
                   parent: Optional[str], is_exported: bool) -> None:
        file = self.files_by_id.get(file_id)
        if file is None:
            return
        qualified = qualified_name or name
        sym = SymRec(id=id, file_path=file.path, name=name, qualified_name=qualified, kind=kind,
                     parent=parent, is_exported=is_exported)
        # Duplicate qualified names in one file (conditional definitions, overloads): first wins.
        file.symbols.setdefault(qualified, sym)
        if parent is None:
            file.top.setdefault(name, sym)
        self.symbols_by_id[id] = sym
        if kind == "method" and not name.startswith("__"):
            self.methods_by_name.setdefault(name, []).append(sym)

    def add_import(self, file_id, local: str, module: str, imported: Optional[str], target_path: Optional[str]) -> None:
        file = self.files_by_id.get(file_id)
        if file is None:
            return
        rec = ImportRec(local=local, module=module, imported=imported, target_path=target_path)
        if file.python:
            if imported == "*":
                file.stars.append(rec)
            elif imported is None and local == module:
                file.modules[module] = rec
            else:
                file.bindings.setdefault(local, rec)
        else:
            if imported is None and local == module:
                return  # side-effect import (`import "./styles.css"`)
            file.bindings.setdefault(local, rec)

    def add_reexport(self, file_id, public: str, module: str, imported: Optional[str],
                     target_path: Optional[str]) -> None:
        file = self.files_by_id.get(file_id)
        if file is not None:
            file.reexports.append(ImportRec(local=public, module=module, imported=imported, target_path=target_path))

    def finish(self) -> None:
        self.path_index = PathIndex(self.files)

    # --------------------------------------------------------------- lookups

    def method(self, cls: SymRec, name: str, seen: Optional[Set[str]] = None, depth: int = 0) -> Optional[SymRec]:
        """``name`` on class ``cls`` or its repository base classes (left-to-right, depth first)."""
        seen = seen if seen is not None else set()
        if cls.key in seen or depth > MAX_MRO_DEPTH:
            return None
        seen.add(cls.key)
        file = self.files.get(cls.file_path)
        if file is not None:
            found = file.symbols.get(f"{cls.qualified_name}.{name}")
            if found is not None:
                return found
        for base in self.bases.get(cls.key, []):
            found = self.method(base, name, seen, depth + 1)
            if found is not None:
                return found
        return None

    def enclosing_class(self, file: FileRec, caller: Optional[str]) -> Optional[SymRec]:
        name = caller
        while name:
            sym = file.symbols.get(name)
            if sym is not None and sym.kind == "class":
                return sym
            name = sym.parent if sym is not None else (name.rsplit(".", 1)[0] if "." in name else None)
        return None

    def export_lookup(self, file: FileRec, name: str, seen: Set[Tuple[str, str]], depth: int = 0):
        """What ``name`` denotes when imported from ``file`` (follows re-exports and barrels)."""
        key = (file.path, name)
        if key in seen or depth > MAX_LOOKUP_DEPTH:
            return _UNRESOLVED
        seen.add(key)
        if file.python:
            if name in file.top:
                return file.top[name]
            if name in file.bindings:
                return self.follow_import(file, file.bindings[name], seen, depth + 1)
            for star in file.stars:
                target = self.files.get(star.target_path or "")
                if target is not None:
                    found = self.export_lookup(target, name, seen, depth + 1)
                    if found is not _UNRESOLVED:
                        return found
            # `from pkg import mod` where pkg/__init__.py does not mention mod.
            if posixpath.basename(file.path) == "__init__.py":
                directory = posixpath.dirname(file.path)
                for candidate in (f"{directory}/{name}.py", f"{directory}/{name}/__init__.py"):
                    sub = self.files.get(candidate.lstrip("/"))
                    if sub is not None:
                        return _Module(sub)
            return _UNRESOLVED

        entries = [e for e in file.export_map if e.get("name") == name]
        for entry in entries:
            if entry.get("kind") in ("reexport",):
                continue
            local = entry.get("local")
            if local and local in file.top:
                return file.top[local]
            if local and local in file.bindings:
                return self.follow_import(file, file.bindings[local], seen, depth + 1)
            if entry.get("kind") == "default" and not local and "default" in file.top:
                return file.top["default"]
        for rec in file.reexports:
            if rec.local != name or rec.imported == "*" and rec.local == "*":
                continue
            target = self.files.get(rec.target_path or "")
            if target is None:
                return _External(rec.module) if rec.target_path is None and not _relative(rec.module) else _UNRESOLVED
            if rec.imported == "*":
                return _Module(target)
            return self.export_lookup(target, rec.imported or name, seen, depth + 1)
        if not entries and name in file.top and file.top[name].is_exported:
            return file.top[name]
        for rec in file.reexports:
            if rec.local == "*" and rec.imported == "*":  # export * from "./x"
                target = self.files.get(rec.target_path or "")
                if target is not None and name != "default":
                    found = self.export_lookup(target, name, seen, depth + 1)
                    if found is not _UNRESOLVED:
                        return found
        return _UNRESOLVED

    def follow_import(self, file: FileRec, rec: ImportRec, seen: Set[Tuple[str, str]], depth: int = 0):
        if rec.target_path is None:
            return _UNRESOLVED if _relative(rec.module) else _External(rec.module)
        target = self.files.get(rec.target_path)
        if target is None:
            return _UNRESOLVED
        if rec.imported is None or rec.imported == "*":
            return _Module(target)
        found = self.export_lookup(target, rec.imported, seen, depth)
        if found is _UNRESOLVED and file.python:
            stem = posixpath.splitext(posixpath.basename(target.path))[0]
            if stem == rec.imported or target.path.endswith(f"/{rec.imported}/__init__.py"):
                return _Module(target)  # `from . import mod` resolved to mod.py itself
        return found

    def member(self, obj, segments: Sequence[str]):
        for segment in segments:
            if obj is _UNRESOLVED:
                return _UNRESOLVED
            if isinstance(obj, _External):
                return _External(f"{obj.text}.{segment}")
            if isinstance(obj, _Module):
                obj = self.export_lookup(obj.file, segment, set())
            elif isinstance(obj, SymRec):
                if obj.kind in TYPE_KINDS:
                    obj = self.method(obj, segment)
                    if obj is None:
                        return _UNRESOLVED
                elif obj.kind == "namespace":
                    file = self.files.get(obj.file_path)
                    obj = file.symbols.get(f"{obj.qualified_name}.{segment}") if file else None
                    if obj is None:
                        return _UNRESOLVED
                else:
                    return _UNRESOLVED
        return obj

    def name_in_scope(self, file: FileRec, caller: Optional[str], name: str):
        """What a bare ``name`` denotes inside ``caller`` (local, file, import, builtin)."""
        scope = caller
        while scope:
            sym = file.symbols.get(scope)
            if sym is None:
                break
            # Function bodies see their nested definitions; a class body sees its members
            # only while executing the class body itself (decorators, class attributes).
            if sym.kind != "class" or scope == caller:
                nested = file.symbols.get(f"{scope}.{name}")
                if nested is not None:
                    return nested
            scope = sym.parent
        if name in file.top:
            return file.top[name]
        if name in file.bindings:
            return self.follow_import(file, file.bindings[name], set())
        if file.python and name in file.modules:
            rec = file.modules[name]
            return _Module(self.files[rec.target_path]) if rec.target_path in self.files else _External(name)
        for star in file.stars:
            target = self.files.get(star.target_path or "")
            if target is not None:
                found = self.export_lookup(target, name, set())
                if found is not _UNRESOLVED:
                    return found
        if file.python and name in PY_BUILTINS or not file.python and name in JS_GLOBALS:
            return _External(name)
        return _UNRESOLVED

    def dotted(self, file: FileRec, caller: Optional[str], segments: Sequence[str]):
        if file.python and len(segments) > 1:
            # `import a.b.c` binds a dotted module path: longest prefix wins.
            for size in range(len(segments) - 1, 0, -1):
                rec = file.modules.get(".".join(segments[:size]))
                if rec is not None:
                    base = _Module(self.files[rec.target_path]) if rec.target_path in self.files \
                        else _External(rec.module)
                    return self.member(base, segments[size:])
        return self.member(self.name_in_scope(file, caller, segments[0]), segments[1:])

    def infer_method(self, name: str) -> Resolution:
        if not name or name in GENERIC_METHODS or name.startswith("__"):
            return Resolution("unresolved")
        candidates = self.methods_by_name.get(name, [])
        if len(candidates) == 1:
            return Resolution("inferred", "low", target=candidates[0])
        if 1 < len(candidates) <= MAX_CANDIDATES:
            return Resolution("ambiguous", "low", candidates=sorted(c.key for c in candidates))
        return Resolution("unresolved")


def _relative(module: str) -> bool:
    return module.startswith(".") or module.startswith("@/")


def _as_resolution(obj, confidence: str = "high", callable_only: bool = True) -> Resolution:
    if isinstance(obj, SymRec):
        if callable_only and obj.kind not in CALLABLE_KINDS and obj.kind not in TYPE_KINDS:
            return Resolution("resolved", confidence, target=obj)
        return Resolution("resolved", confidence, target=obj)
    if isinstance(obj, _External):
        return Resolution("external")
    if isinstance(obj, _Module):
        # Calling a module object is not meaningful; keep the file as context only.
        return Resolution("unresolved", target_path=obj.file.path)
    return Resolution("unresolved")


def resolve_call(model: RepoModel, file: FileRec, caller: Optional[str], callee: str, form: str,
                 info: Optional[dict]) -> Resolution:
    """Resolve one stored call site."""
    info = info or {}
    name = info.get("name") or callee.rsplit(".", 1)[-1]
    if form in ("dynamic", "dynamic_import"):
        argument = info.get("argument")
        target_path = None
        if form == "dynamic_import" and argument and model.path_index is not None:
            target_path = resolve_import(file.path, file.language, argument, None, model.path_index)
        return Resolution("dynamic", target_path=target_path)
    if form == "self":
        cls = model.enclosing_class(file, caller)
        if cls is None:
            return Resolution("unresolved")
        found = model.method(cls, name)
        return Resolution("resolved", "high", target=found) if found else Resolution("unresolved")
    if form == "super":
        cls = model.enclosing_class(file, caller)
        if cls is None:
            return Resolution("unresolved")
        wanted = "__init__" if file.python and name == "__init__" else name
        for base in model.bases.get(cls.key, []):
            found = model.method(base, wanted)
            if found is not None:
                return Resolution("resolved", "high", target=found)
            if wanted in ("constructor", "__init__"):
                return Resolution("resolved", "high", target=base)  # implicit constructor
        if cls.key in model.external_bases:
            return Resolution("external")  # e.g. super().__init__() of a class extending Exception
        return Resolution("unresolved")

    segments = callee.split(".")
    if not all(segment.isidentifier() or segment.replace("$", "").isidentifier() for segment in segments):
        # The receiver is an expression (call result, subscript): its type is unknown, exactly like an
        # untyped local, so a method call gets the same name-based inference (never confirmed).
        return model.infer_method(name) if form == "method" and name.isidentifier() else Resolution("unresolved")
    if len(segments) == 1:
        return _as_resolution(model.name_in_scope(file, caller, segments[0]))

    receiver = segments[0]
    resolved_root = model.name_in_scope(file, caller, receiver)
    python_module = file.python and any(".".join(segments[:k]) in file.modules for k in range(1, len(segments)))
    if resolved_root is not _UNRESOLVED or python_module:
        obj = model.dotted(file, caller, segments)
        return _as_resolution(obj)
    receiver_type = info.get("receiver_type")
    if receiver_type and len(segments) == 2:
        cls = model.dotted(file, caller, receiver_type.split("."))
        if isinstance(cls, SymRec) and cls.kind in TYPE_KINDS:
            found = model.method(cls, name)
            if found is not None:
                return Resolution("resolved", "medium", target=found)
            return Resolution("unresolved")
        if isinstance(cls, _External):
            return Resolution("external")
    if form in ("jsx", "new", "decorator"):
        return Resolution("unresolved")
    # Unknown receiver (parameter, attribute, local): name-based inference only.
    return model.infer_method(name)


def resolve_base(model: RepoModel, file: FileRec, cls_qualified: str, base: str) -> Resolution:
    """Resolve a base class / interface written in a class declaration."""
    cls = file.symbols.get(cls_qualified)
    scope = cls.parent if cls is not None else None
    segments = base.split(".")
    if not all(segment.isidentifier() for segment in segments):
        return Resolution("unresolved")
    obj = model.dotted(file, scope, segments)
    if isinstance(obj, SymRec):
        if obj.kind in TYPE_KINDS and not (cls is not None and obj.key == cls.key):
            return Resolution("resolved", "high", target=obj)
        return Resolution("unresolved")
    if isinstance(obj, _External):
        return Resolution("external")
    return Resolution("unresolved")


def file_cycles(edges: Iterable[Tuple[str, str]], limit: int = 20) -> List[List[str]]:
    """Strongly connected components (size > 1) of a file graph: import cycles."""
    graph: Dict[str, Set[str]] = {}
    for source, target in edges:
        if source != target:
            graph.setdefault(source, set()).add(target)
            graph.setdefault(target, set())
    index: Dict[str, int] = {}
    low: Dict[str, int] = {}
    on_stack: Set[str] = set()
    stack: List[str] = []
    result: List[List[str]] = []
    counter = [0]

    for root in sorted(graph):
        if root in index:
            continue
        work = [(root, iter(sorted(graph[root])))]
        index[root] = low[root] = counter[0]
        counter[0] += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            advanced = False
            for child in children:
                if child not in index:
                    index[child] = low[child] = counter[0]
                    counter[0] += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(sorted(graph[child]))))
                    advanced = True
                    break
                if child in on_stack:
                    low[node] = min(low[node], index[child])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                if len(component) > 1:
                    result.append(sorted(component))
    result.sort(key=lambda c: (-len(c), c))
    return result[:limit]
