"""Call-site and heritage extraction from Tree-sitter syntax trees (Phase 6, M1).

Runs on the tree the indexer already parsed; nothing is executed. For every call,
instantiation, JSX component usage and decorator application it records where it
happens (line, column, innermost enclosing symbol) and how the callee is written.
Resolving what the callee *is* happens later, against the whole repository
(``app.graph.resolver``).

Extraction never raises: on an unexpected tree shape the site is skipped, and a
file with more than ``MAX_CALL_SITES`` sites is truncated (flagged in the result).
"""

import logging
import re
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from tree_sitter import Node

from app.indexing.parsing.common import named_children, string_literal_value, text
from app.indexing.parsing.models import CallSite, Heritage, Import, Symbol, SymbolKind

logger = logging.getLogger(__name__)

MAX_CALL_SITES = 5000
MAX_CALLEE_CHARS = 300
_WHITESPACE = re.compile(r"\s+")
_GENERIC = re.compile(r"[\[<].*$", re.DOTALL)

PY_SELF = {"self", "cls"}
JS_CLASS_NODES = {"class_declaration", "class", "abstract_class_declaration"}
SCOPE_KINDS = {SymbolKind.FUNCTION, SymbolKind.METHOD, SymbolKind.CLASS, SymbolKind.INTERFACE}


def _clip(value: str) -> str:
    return _WHITESPACE.sub(" ", value).strip()[:MAX_CALLEE_CHARS]


def _python_string(node: Optional[Node]) -> Optional[str]:
    if node is None or node.type != "string":
        return None
    parts = [text(c) for c in node.children if c.type == "string_content"]
    if not parts and len(text(node)) >= 2:
        return None
    return "".join(parts)


def import_bindings(imports: Iterable[Import], language: str) -> Set[str]:
    """Local names introduced by the file's imports."""
    names: Set[str] = set()
    for imp in imports:
        if imp.alias:
            names.add(imp.alias)
        elif imp.imported and imp.imported not in ("*", "default"):
            names.add(imp.imported)
        elif language == "python" and imp.imported is None and imp.module:
            names.add(imp.module.lstrip(".").split(".")[0])
    names.discard("")
    return names


class _Scopes:
    """Innermost enclosing function/method/class for a node, by symbol span."""

    def __init__(self, symbols: Sequence[Symbol]):
        self.by_span: Dict[Tuple[int, int], Symbol] = {}
        for symbol in symbols:
            if symbol.kind not in SCOPE_KINDS:
                continue
            key = (symbol.start_byte, symbol.end_byte)
            current = self.by_span.get(key)
            # Same span: the more deeply nested symbol is the innermost one.
            if current is None or len(symbol.qualified_name) > len(current.qualified_name):
                self.by_span[key] = symbol


class _Extractor:
    def __init__(self, language: str, source: bytes, root: Node, symbols: Sequence[Symbol],
                 imports: Sequence[Import]):
        self.language = language
        self.python = language == "python"
        self.source = source
        self.root = root
        self.symbols = symbols
        self.scopes = _Scopes(symbols)
        self.bindings = import_bindings(imports, language)
        self.calls: List[CallSite] = []
        self.heritage: List[Heritage] = []
        self.truncated = False
        # Per-scope local variable -> constructor written as `x = Foo()` / `new Foo()`.
        self.local_types: Dict[Optional[str], Dict[str, str]] = {}

    # ------------------------------------------------------------------ walk

    def run(self) -> None:
        # Iterative pre-order walk in document order. Each entry carries the
        # enclosing symbol and the one outside it (used for decorators, which run
        # in the scope around the definition they decorate).
        stack: List[Tuple[Node, Optional[Symbol], Optional[Symbol]]] = [(self.root, None, None)]
        while stack:
            node, enclosing, outside = stack.pop()
            span_symbol = self.scopes.by_span.get((node.start_byte, node.end_byte))
            if span_symbol is not None and span_symbol is not enclosing:
                outside, enclosing = enclosing, span_symbol
            scope = enclosing
            if node.type == "decorator" and enclosing is not None and self._decorates(node, enclosing):
                scope = outside
                enclosing = outside
            try:
                self._visit(node, scope)
            except Exception:  # pragma: no cover - defensive: unexpected tree shapes
                logger.debug("Skipping call site at line %s", node.start_point[0] + 1, exc_info=True)
            if self.truncated:
                return
            for child in reversed(node.children):
                if child.is_named:
                    stack.append((child, enclosing, outside))

    @staticmethod
    def _decorates(decorator: Node, symbol: Symbol) -> bool:
        """Whether ``decorator`` decorates ``symbol`` itself (not a member inside it)."""
        parent = decorator.parent
        for _ in range(2):  # decorated_definition / class node, or export_statement around it
            if parent is None:
                return False
            if (parent.start_byte, parent.end_byte) == (symbol.start_byte, symbol.end_byte):
                return True
            parent = parent.parent
        return False

    def _visit(self, node: Node, scope: Optional[Symbol]) -> None:
        kind = node.type
        if self.python:
            if kind == "call":
                self._python_call(node, scope)
            elif kind == "decorator":
                self._decorator(node, scope)
            elif kind == "assignment":
                self._python_assignment(node, scope)
            elif kind == "class_definition":
                self._python_heritage(node, scope)
            return
        if kind == "call_expression":
            self._js_call(node, scope)
        elif kind == "new_expression":
            self._js_new(node, scope)
        elif kind in ("jsx_opening_element", "jsx_self_closing_element"):
            self._jsx(node, scope)
        elif kind == "decorator":
            self._decorator(node, scope)
        elif kind == "variable_declarator":
            self._js_declarator(node, scope)
        elif kind == "assignment_expression":
            self._js_assignment(node, scope)
        elif kind in JS_CLASS_NODES:
            self._js_heritage(node, scope)
        elif kind == "interface_declaration":
            self._interface_heritage(node, scope)

    # ----------------------------------------------------------------- record

    def _add(self, node: Node, scope: Optional[Symbol], callee: str, name: str, form: str,
             receiver: Optional[str] = None, dynamic: bool = False, argument: Optional[str] = None) -> None:
        if len(self.calls) >= MAX_CALL_SITES:
            self.truncated = True
            return
        callee = _clip(callee)
        caller = scope.qualified_name if scope is not None else None
        receiver_type = None
        if receiver and receiver not in PY_SELF | {"this", "super"} and form == "method":
            receiver_type = self.local_types.get(caller, {}).get(receiver)
        root = callee.split(".")[0].split("(")[0].strip()
        binding = root if root in self.bindings else None
        self.calls.append(CallSite(
            callee=callee, name=name[:255], line=node.start_point[0] + 1, column=node.start_point[1] + 1,
            form=form, caller=caller, receiver=receiver, receiver_type=receiver_type, binding=binding,
            dynamic=dynamic, argument=argument[:MAX_CALLEE_CHARS] if argument else None,
        ))

    def _add_heritage(self, node: Node, scope: Optional[Symbol], base: str, kind: str) -> None:
        if scope is None or scope.kind not in (SymbolKind.CLASS, SymbolKind.INTERFACE):
            return
        base = _clip(_GENERIC.sub("", base))
        if base:
            self.heritage.append(Heritage(symbol=scope.qualified_name, base=base, kind=kind,
                                          line=node.start_point[0] + 1, column=node.start_point[1] + 1))

    # ---------------------------------------------------------------- helpers

    def _dotted(self, node: Optional[Node]) -> Optional[List[str]]:
        """``a.b.c`` as segments when the expression is a plain dotted name."""
        if node is None:
            return None
        if node.type in ("identifier", "this", "super", "property_identifier", "type_identifier"):
            return [text(node)]
        if node.type == "nested_identifier":
            return text(node).split(".")
        if node.type in ("attribute", "member_expression"):
            obj = node.child_by_field_name("object")
            prop = node.child_by_field_name("attribute" if node.type == "attribute" else "property")
            head = self._dotted(obj)
            if head is None or prop is None:
                return None
            return head + [text(prop)]
        return None

    def _member_call(self, node: Node, scope: Optional[Symbol], function: Node, form_hint: str) -> None:
        segments = self._dotted(function)
        name = text(function.child_by_field_name("attribute" if self.python else "property"))
        obj = function.child_by_field_name("object")
        if obj is not None and (obj.type == "super" or (
                self.python and obj.type == "call" and text(obj.child_by_field_name("function")) == "super")):
            self._add(node, scope, f"super.{name}", name, "super", receiver="super")
            return
        if segments is None:  # receiver is an expression (call result, subscript, ...)
            self._add(node, scope, text(function), name, "method" if form_hint == "call" else form_hint)
            return
        root = segments[0]
        if len(segments) == 2 and root in (PY_SELF if self.python else {"this"}):
            form = "self" if form_hint == "call" else form_hint
            self._add(node, scope, ".".join(segments), name, form, receiver=root)
            return
        form = "method" if form_hint == "call" else form_hint
        self._add(node, scope, ".".join(segments), name, form, receiver=root)

    # ----------------------------------------------------------------- python

    def _python_call(self, node: Node, scope: Optional[Symbol]) -> None:
        function = node.child_by_field_name("function")
        if function is None:
            return
        in_decorator = node.parent is not None and node.parent.type == "decorator"
        hint = "decorator" if in_decorator else "call"
        args = list(named_children(node.child_by_field_name("arguments")))
        if function.type == "identifier":
            name = text(function)
            if name == "super":
                return  # recorded through the attribute access `super().m`
            if name == "getattr":
                literal = _python_string(args[1]) if len(args) > 1 else None
                self._add(node, scope, f"getattr(..., {literal!r})" if literal else "getattr(...)",
                          literal or "getattr", "dynamic", dynamic=True, argument=literal)
                return
            if name == "__import__":
                literal = _python_string(args[0]) if args else None
                self._add(node, scope, "__import__", "__import__", "dynamic_import", dynamic=True, argument=literal)
                return
            self._add(node, scope, name, name, hint)
        elif function.type == "attribute":
            segments = self._dotted(function)
            if segments in (["importlib", "import_module"],):
                literal = _python_string(args[0]) if args else None
                self._add(node, scope, "importlib.import_module", "import_module", "dynamic_import",
                          dynamic=True, argument=literal)
                return
            self._member_call(node, scope, function, hint)
        else:
            # Calling the result of an expression: `getattr(o, "x")()`, `fns[0]()`.
            dynamic = function.type == "call" and text(function.child_by_field_name("function")) == "getattr"
            if not dynamic:
                self._add(node, scope, text(function), "", "call")

    def _decorator(self, node: Node, scope: Optional[Symbol]) -> None:
        expr = next(named_children(node), None)
        if expr is None or expr.type in ("call", "call_expression"):
            return  # the call node is recorded with form "decorator"
        segments = self._dotted(expr)
        if segments:
            self._add(node, scope, ".".join(segments), segments[-1], "decorator",
                      receiver=segments[0] if len(segments) > 1 else None)

    def _python_assignment(self, node: Node, scope: Optional[Symbol]) -> None:
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        if left is None or right is None or left.type != "identifier" or right.type != "call":
            return
        segments = self._dotted(right.child_by_field_name("function"))
        if segments and segments[-1][:1].isupper():
            caller = scope.qualified_name if scope is not None else None
            self.local_types.setdefault(caller, {})[text(left)] = ".".join(segments)

    def _python_heritage(self, node: Node, scope: Optional[Symbol]) -> None:
        for arg in named_children(node.child_by_field_name("superclasses")):
            if arg.type in ("keyword_argument", "comment", "list_splat", "dictionary_splat"):
                continue
            target = arg.child_by_field_name("value") if arg.type == "subscript" else arg
            segments = self._dotted(target)
            if segments:
                self._add_heritage(arg, scope, ".".join(segments), "extends")

    # ------------------------------------------------------------- javascript

    def _js_call(self, node: Node, scope: Optional[Symbol]) -> None:
        function = node.child_by_field_name("function")
        if function is None:
            return
        in_decorator = node.parent is not None and node.parent.type == "decorator"
        hint = "decorator" if in_decorator else "call"
        args = list(named_children(node.child_by_field_name("arguments")))
        literal = string_literal_value(args[0]) if args else None
        if function.type == "import":
            if literal is None:  # literal specifiers are recorded as IMPORTS
                self._add(node, scope, "import(...)", "import", "dynamic_import", dynamic=True)
            return
        if function.type == "identifier" and text(function) == "require":
            if literal is None:
                self._add(node, scope, "require(...)", "require", "dynamic_import", dynamic=True)
            return
        if function.type == "super":
            self._add(node, scope, "super", "constructor", "super", receiver="super")
            return
        if function.type == "identifier":
            self._add(node, scope, text(function), text(function), hint)
        elif function.type == "member_expression":
            prop = function.child_by_field_name("property")
            if function.child_by_field_name("object") is not None and prop is not None:
                self._member_call(node, scope, function, hint)
        elif function.type == "subscript_expression":
            self._add(node, scope, text(function), "", "dynamic", dynamic=True)
        else:
            self._add(node, scope, text(function), "", "call")

    def _js_new(self, node: Node, scope: Optional[Symbol]) -> None:
        constructor = node.child_by_field_name("constructor")
        segments = self._dotted(constructor)
        if segments:
            self._add(node, scope, ".".join(segments), segments[-1], "new",
                      receiver=segments[0] if len(segments) > 1 else None)
        elif constructor is not None:
            self._add(node, scope, text(constructor), "", "new")

    def _jsx(self, node: Node, scope: Optional[Symbol]) -> None:
        segments = self._dotted(node.child_by_field_name("name"))
        if not segments or not segments[-1][:1].isupper() and len(segments) == 1:
            return  # intrinsic element (<div>)
        self._add(node, scope, ".".join(segments), segments[-1], "jsx",
                  receiver=segments[0] if len(segments) > 1 else None)

    def _remember_constructor(self, scope: Optional[Symbol], name_node: Optional[Node], value: Optional[Node]) -> None:
        if name_node is None or value is None or name_node.type != "identifier" or value.type != "new_expression":
            return
        segments = self._dotted(value.child_by_field_name("constructor"))
        if segments:
            caller = scope.qualified_name if scope is not None else None
            self.local_types.setdefault(caller, {})[text(name_node)] = ".".join(segments)

    def _js_declarator(self, node: Node, scope: Optional[Symbol]) -> None:
        self._remember_constructor(scope, node.child_by_field_name("name"), node.child_by_field_name("value"))

    def _js_assignment(self, node: Node, scope: Optional[Symbol]) -> None:
        self._remember_constructor(scope, node.child_by_field_name("left"), node.child_by_field_name("right"))

    def _js_heritage(self, node: Node, scope: Optional[Symbol]) -> None:
        for heritage in (c for c in node.children if c.type == "class_heritage"):
            for clause in named_children(heritage):
                if clause.type == "extends_clause":
                    for value in named_children(clause):
                        if value.type != "type_arguments":
                            self._heritage_value(value, scope, "extends")
                elif clause.type == "implements_clause":
                    for value in named_children(clause):
                        self._heritage_value(value, scope, "implements")
                else:  # JavaScript: `extends <expression>`
                    self._heritage_value(clause, scope, "extends")

    def _interface_heritage(self, node: Node, scope: Optional[Symbol]) -> None:
        for clause in (c for c in named_children(node) if c.type == "extends_type_clause"):
            for value in named_children(clause):
                self._heritage_value(value, scope, "extends")

    def _heritage_value(self, value: Node, scope: Optional[Symbol], kind: str) -> None:
        if value.type == "generic_type":
            value = value.child_by_field_name("name") or value
        segments = self._dotted(value)
        if segments:
            self._add_heritage(value, scope, ".".join(segments), kind)


def extract_sites(language: str, source: bytes, root: Node, symbols: Sequence[Symbol],
                  imports: Sequence[Import]) -> Tuple[Tuple[CallSite, ...], Tuple[Heritage, ...], bool]:
    """Call sites and heritage of one parsed file. Never raises."""
    extractor = _Extractor(language, source, root, symbols, imports)
    try:
        extractor.run()
    except Exception:  # pragma: no cover - defensive
        logger.warning("Call-site extraction failed; keeping what was extracted", exc_info=True)
    return tuple(extractor.calls), tuple(extractor.heritage), extractor.truncated
