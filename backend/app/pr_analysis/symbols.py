"""Changed functions/classes and signature comparison (Tree-sitter, deterministic).

Base and head versions of a file are parsed separately; head line numbers are only
ever compared with head symbols and base line numbers with base symbols.
"""

import logging
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

from app.indexing.parsing import parse_file
from app.indexing.parsing.models import Symbol

logger = logging.getLogger(__name__)

MODULE = "<module>"
FUNCTION_KINDS = ("function", "method")

# Parameter node types per grammar.
_PY_PARAM_TYPES = {"identifier", "typed_parameter", "default_parameter", "typed_default_parameter",
                   "list_splat_pattern", "dictionary_splat_pattern", "keyword_separator", "positional_separator"}
_JS_PARAM_TYPES = {"identifier", "required_parameter", "optional_parameter", "assignment_pattern", "rest_pattern",
                   "object_pattern", "array_pattern"}


@dataclass(frozen=True)
class Param:
    name: str
    required: bool
    kind: str  # positional, keyword_only, var_positional, var_keyword


@dataclass
class SymbolInfo:
    name: str
    qualified_name: str
    kind: str
    start_line: int
    end_line: int
    signature: Optional[str]
    is_public: bool
    params: Optional[List[Param]] = None  # None: not a function, or not parseable


@dataclass
class FileSymbols:
    symbols: List[SymbolInfo] = field(default_factory=list)
    has_errors: bool = False
    tree: object = None
    source: bytes = b""

    def by_name(self) -> Dict[str, SymbolInfo]:
        return {s.qualified_name: s for s in self.symbols}

    def innermost(self, line: int) -> Optional[SymbolInfo]:
        best: Optional[SymbolInfo] = None
        for symbol in self.symbols:
            if symbol.start_line <= line <= symbol.end_line:
                if best is None or (symbol.end_line - symbol.start_line) < (best.end_line - best.start_line):
                    best = symbol
        return best


@dataclass
class ChangedSymbol:
    qualified_name: str
    kind: str
    change: str  # added, modified, removed
    side: str  # head (added/modified) or base (removed)
    start_line: int
    end_line: int
    signature: Optional[str] = None
    is_public: bool = False

    def as_dict(self) -> Dict[str, object]:
        return {"name": self.qualified_name, "kind": self.kind, "change": self.change, "side": self.side,
                "start_line": self.start_line, "end_line": self.end_line,
                "signature": (self.signature or "")[:300] or None, "is_public": self.is_public}


@dataclass
class SignatureChange:
    qualified_name: str
    kind: str  # removed_symbol, removed_param, new_required_param, reordered_params
    detail: str
    base_symbol: SymbolInfo
    head_symbol: Optional[SymbolInfo]


def _node_text(source: bytes, node) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _find_function_node(root, start_byte: int, end_byte: int):
    """Smallest node spanning exactly the symbol that has a parameters field."""
    stack = [root]
    while stack:
        node = stack.pop()
        if node.end_byte < start_byte or node.start_byte > end_byte:
            continue
        params = node.child_by_field_name("parameters")
        if params is not None and node.start_byte >= start_byte and node.end_byte <= end_byte:
            return node
        stack.extend(reversed(node.children))
    return None


def _python_params(source: bytes, params_node) -> List[Param]:
    result: List[Param] = []
    keyword_only = False
    for child in params_node.named_children:
        kind = child.type
        if kind not in _PY_PARAM_TYPES:
            continue
        if kind == "keyword_separator":
            keyword_only = True
            continue
        if kind == "positional_separator":
            continue
        if kind == "list_splat_pattern":
            name = _node_text(source, child).lstrip("*")
            result.append(Param(name, False, "var_positional"))
            keyword_only = True
            continue
        if kind == "dictionary_splat_pattern":
            result.append(Param(_node_text(source, child).lstrip("*"), False, "var_keyword"))
            continue
        if kind == "identifier":
            name, required = _node_text(source, child), True
        else:
            name_node = child.child_by_field_name("name") or (child.named_children[0] if child.named_children else None)
            if name_node is None:
                continue
            if name_node.type in ("list_splat_pattern", "dictionary_splat_pattern"):
                text = _node_text(source, name_node)
                result.append(Param(text.lstrip("*"), False,
                                    "var_keyword" if text.startswith("**") else "var_positional"))
                if not text.startswith("**"):
                    keyword_only = True
                continue
            name = _node_text(source, name_node)
            required = kind in ("typed_parameter",)
        result.append(Param(name, required, "keyword_only" if keyword_only else "positional"))
    if result and result[0].name in ("self", "cls"):
        result = result[1:]
    return result


def _js_params(source: bytes, params_node) -> List[Param]:
    result: List[Param] = []
    for index, child in enumerate(params_node.named_children):
        kind = child.type
        if kind not in _JS_PARAM_TYPES:
            continue
        text = _node_text(source, child)
        if kind == "rest_pattern" or text.startswith("..."):
            result.append(Param(text.lstrip(".").split(":")[0].strip(), False, "var_positional"))
            continue
        if kind == "identifier":
            result.append(Param(text, True, "positional"))
            continue
        if kind in ("object_pattern", "array_pattern"):
            result.append(Param(f"<destructured#{index}>", True, "positional"))
            continue
        if kind == "assignment_pattern":
            left = child.child_by_field_name("left")
            result.append(Param(_node_text(source, left) if left else text, False, "positional"))
            continue
        # TypeScript required_parameter / optional_parameter
        pattern = child.child_by_field_name("pattern")
        name = _node_text(source, pattern) if pattern is not None else text.split(":")[0].strip()
        if pattern is not None and pattern.type == "rest_pattern":
            result.append(Param(name.lstrip("."), False, "var_positional"))
            continue
        optional = kind == "optional_parameter" or child.child_by_field_name("value") is not None
        if name.startswith("{") or name.startswith("["):
            name = f"<destructured#{index}>"
        result.append(Param(name, not optional, "positional"))
    if result and result[0].name == "this":  # TS explicit this parameter
        result = result[1:]
    return result


def _is_public(symbol: Symbol, language: str, exported_names: Set[str], public_classes: Set[str]) -> bool:
    name = symbol.name
    if name.startswith("_") and not (name.startswith("__") and name.endswith("__")):
        return False
    if (symbol.signature or "").lstrip().startswith(("private ", "protected ", "#")):
        return False  # TypeScript / JS private members
    if language == "python":
        if symbol.parent is None:
            return True
        return symbol.parent in public_classes and symbol.kind == "method"
    if symbol.parent is None:
        return symbol.is_exported or name in exported_names
    return symbol.parent in public_classes and symbol.kind == "method" and not name.startswith("#")


def extract_symbols(path: str, language: str, text: str) -> FileSymbols:
    try:
        parsed = parse_file(path, language, text)
    except Exception as exc:  # parser failure must not fail the analysis
        logger.warning("Parsing %s failed: %s", path, type(exc).__name__)
        return FileSymbols(has_errors=True)
    result = parsed.result
    exported_names = {e.local_name or e.name for e in result.exports}
    public_classes: Set[str] = set()
    for symbol in result.symbols:
        if symbol.kind == "class" and symbol.parent is None and _is_public(symbol, language, exported_names, set()):
            public_classes.add(symbol.qualified_name)
    infos: List[SymbolInfo] = []
    root = parsed.tree.root_node
    for symbol in result.symbols:
        params = None
        if symbol.kind in FUNCTION_KINDS:
            node = _find_function_node(root, symbol.start_byte, symbol.end_byte)
            params_node = node.child_by_field_name("parameters") if node is not None else None
            if params_node is not None:
                params = (_python_params(parsed.source, params_node) if language == "python"
                          else _js_params(parsed.source, params_node))
        infos.append(SymbolInfo(
            name=symbol.name, qualified_name=symbol.qualified_name, kind=symbol.kind,
            start_line=symbol.start_line, end_line=symbol.end_line, signature=symbol.signature,
            is_public=_is_public(symbol, language, exported_names, public_classes), params=params,
        ))
    return FileSymbols(symbols=infos, has_errors=result.has_errors, tree=parsed.tree, source=parsed.source)


def changed_symbols(head: Optional[FileSymbols], base: Optional[FileSymbols],
                    added_lines: Iterable[int], removed_lines: Iterable[int]) -> List[ChangedSymbol]:
    """Innermost symbols touched by the diff.

    Added head lines are attributed to head symbols, removed base lines to base
    symbols (a base symbol that still exists in head is reported as modified at its
    head location). Lines outside every symbol are attributed to ``<module>``.
    """
    head_by_name = head.by_name() if head else {}
    base_by_name = base.by_name() if base else {}
    found: Dict[str, ChangedSymbol] = {}
    module_lines: Dict[str, List[int]] = {"head": [], "base": []}

    for line in sorted(set(added_lines)):
        symbol = head.innermost(line) if head else None
        if symbol is None:
            module_lines["head"].append(line)
            continue
        if symbol.qualified_name in found:
            continue
        change = "modified" if (base is not None and symbol.qualified_name in base_by_name) else "added"
        found[symbol.qualified_name] = ChangedSymbol(symbol.qualified_name, symbol.kind, change, "head",
                                                     symbol.start_line, symbol.end_line, symbol.signature,
                                                     symbol.is_public)
    for line in sorted(set(removed_lines)):
        symbol = base.innermost(line) if base else None
        if symbol is None:
            module_lines["base"].append(line)
            continue
        if symbol.qualified_name in found:
            continue
        current = head_by_name.get(symbol.qualified_name)
        if current is not None:
            found[symbol.qualified_name] = ChangedSymbol(current.qualified_name, current.kind, "modified", "head",
                                                         current.start_line, current.end_line, current.signature,
                                                         current.is_public)
        else:
            found[symbol.qualified_name] = ChangedSymbol(symbol.qualified_name, symbol.kind, "removed", "base",
                                                         symbol.start_line, symbol.end_line, symbol.signature,
                                                         symbol.is_public)
    # Base symbols that vanished entirely even though no removed line fell inside an
    # innermost span of theirs (e.g. a whole class removed: its methods were found).
    if base is not None and head is not None:
        for name, symbol in base_by_name.items():
            if name not in head_by_name and name not in found:
                if any(symbol.start_line <= l <= symbol.end_line for l in removed_lines):
                    found[name] = ChangedSymbol(name, symbol.kind, "removed", "base", symbol.start_line,
                                                symbol.end_line, symbol.signature, symbol.is_public)
    result = sorted(found.values(), key=lambda c: (c.side, c.start_line, c.qualified_name))
    for side in ("head", "base"):
        if module_lines[side]:
            lines = module_lines[side]
            # A file that exists on one side only was added (or removed) as a whole.
            change = "added" if base is None else "removed" if head is None else "modified"
            result.append(ChangedSymbol(MODULE, "module", change, side, min(lines), max(lines)))
    return result


def _param_names(params: List[Param]) -> List[str]:
    return [p.name for p in params if p.kind in ("positional", "keyword_only")]


def compare_signatures(base: FileSymbols, head: Optional[FileSymbols]) -> List[SignatureChange]:
    """Public API changes between base and head (deterministic breaking-change signals)."""
    changes: List[SignatureChange] = []
    head_by_name = head.by_name() if head else {}
    for name, old in base.by_name().items():
        if not old.is_public:
            continue
        new = head_by_name.get(name)
        if new is None:
            if old.kind in FUNCTION_KINDS + ("class",) and (old.kind != "method" or name.split(".")[0] in head_by_name):
                changes.append(SignatureChange(name, "removed_symbol", f"Public {old.kind} `{name}` was removed.",
                                               old, None))
            continue
        if old.params is None or new.params is None or old.kind not in FUNCTION_KINDS:
            continue
        new_has_var_kw = any(p.kind == "var_keyword" for p in new.params)
        new_has_var_pos = any(p.kind == "var_positional" for p in new.params)
        new_names = {p.name for p in new.params}
        old_names = {p.name for p in old.params}
        for p in old.params:
            if p.kind in ("positional", "keyword_only") and p.name not in new_names and not p.name.startswith("<"):
                if (p.kind == "keyword_only" and new_has_var_kw) or (p.kind == "positional" and new_has_var_pos and new_has_var_kw):
                    continue
                changes.append(SignatureChange(name, "removed_param", f"Parameter `{p.name}` was removed from `{name}`.",
                                               old, new))
        for p in new.params:
            if p.required and p.name not in old_names and p.kind in ("positional", "keyword_only") \
                    and not p.name.startswith("<"):
                changes.append(SignatureChange(name, "new_required_param",
                                               f"`{name}` now requires a new parameter `{p.name}`.", old, new))
        old_required = [p.name for p in old.params if p.kind == "positional" and p.name in new_names]
        new_order = [p.name for p in new.params if p.kind == "positional" and p.name in old_names]
        if old_required != new_order and sorted(old_required) == sorted(new_order) and len(old_required) > 1:
            changes.append(SignatureChange(name, "reordered_params",
                                           f"Positional parameters of `{name}` were reordered "
                                           f"({', '.join(old_required)} -> {', '.join(new_order)}).", old, new))
    return changes
