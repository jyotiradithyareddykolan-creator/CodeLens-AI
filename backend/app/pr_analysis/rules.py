"""Deterministic checks on the changed code (Tree-sitter; repository code is never run).

Rules only fire on syntax nodes that start on a line *added* by the PR, so existing
code is not re-reported. Each rule states whether a match is a confirmed issue (the
construct itself is the problem) or a potential risk (depends on data flow or intent
that static matching cannot see).
"""

import re
from dataclasses import dataclass
from typing import Callable, Dict, Iterator, List, Optional, Set

from app.indexing.secret_scanner import TOKEN_RULES, scan_text

_INTERPOLATION_PY = ("interpolation",)
_PY_FUNCTION = ("function_definition", "lambda")
_PY_LOOPS = ("for_statement", "while_statement", "list_comprehension", "set_comprehension",
             "dictionary_comprehension", "generator_expression")
_JS_FUNCTION = ("function_declaration", "function_expression", "arrow_function", "method_definition",
                "generator_function_declaration", "function")
_JS_LOOPS = ("for_statement", "for_in_statement", "while_statement", "do_statement")

# Calls that usually hit a database or the network.
_IO_CALL = re.compile(
    r"(?:^|\.)(?:session|db|cursor|conn|connection|engine|collection|objects|repo|repository)"
    r"\.(?:execute|executemany|query|get|filter|filter_by|scalar|scalars|fetch\w*|find|find_one|findOne|findMany|"
    r"findUnique|first|all|one|select|insert|update|delete|count|aggregate)$"
    r"|^(?:requests|httpx|axios|urllib\.request)\.\w+$|^(?:fetch|urlopen)$|\.objects\.(?:get|filter)$"
)
_SHELL_CALLS = {"os.system", "os.popen", "subprocess.getoutput", "subprocess.getstatusoutput"}
_SUBPROCESS_CALLS = {"subprocess.run", "subprocess.call", "subprocess.check_call", "subprocess.check_output",
                     "subprocess.Popen"}
_CONFIRMED_SECRET_RULES = {rule for rule, _ in TOKEN_RULES}


@dataclass
class RuleMatch:
    rule_id: str
    category: str
    severity: str
    kind: str
    title: str
    explanation: str
    suggestion: str
    start_line: int
    end_line: int


def _text(source: bytes, node) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _line(node) -> int:
    return node.start_point[0] + 1


def _end_line(node) -> int:
    return node.end_point[0] + 1


def _walk(root) -> Iterator:
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.children))


def _ancestors(node) -> Iterator:
    parent = node.parent
    while parent is not None:
        yield parent
        parent = parent.parent


def _in_loop(node, loops, functions) -> bool:
    for ancestor in _ancestors(node):
        if ancestor.type in functions:
            return False
        if ancestor.type in loops:
            return True
    return False


def _enclosing_py_function(node):
    for ancestor in _ancestors(node):
        if ancestor.type == "function_definition":
            return ancestor
    return None


def _is_async_def(node) -> bool:
    return node is not None and any(child.type == "async" for child in node.children)


def _py_dynamic_string(source: bytes, node) -> bool:
    """f-string with placeholders, ``"..." + x``, ``"..." % x`` or ``"...".format(x)``."""
    if node is None:
        return False
    if node.type == "string":
        return any(child.type in _INTERPOLATION_PY for child in node.children)
    if node.type == "binary_operator":
        operator = node.child_by_field_name("operator")
        op = _text(source, operator) if operator is not None else ""
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        has_string = any(n is not None and n.type in ("string", "concatenated_string") for n in (left, right))
        return op in ("+", "%") and has_string and not all(
            n is not None and n.type == "string" for n in (left, right))
    if node.type == "call":
        function = node.child_by_field_name("function")
        return function is not None and function.type == "attribute" and _text(source, function).endswith(".format")
    return False


def _js_dynamic_string(source: bytes, node) -> bool:
    if node is None:
        return False
    if node.type == "template_string":
        return any(child.type == "template_substitution" for child in node.children)
    if node.type == "binary_expression":
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        strings = [n for n in (left, right) if n is not None and n.type in ("string", "template_string")]
        return bool(strings) and len(strings) < 2
    return False


def _first_arg(node):
    args = node.child_by_field_name("arguments")
    if args is None:
        return None
    for child in args.named_children:
        if child.type not in ("comment",):
            return child
    return None


def _keyword_value(source: bytes, call, name: str):
    args = call.child_by_field_name("arguments")
    if args is None:
        return None
    for child in args.named_children:
        if child.type == "keyword_argument":
            key = child.child_by_field_name("name")
            if key is not None and _text(source, key) == name:
                return child.child_by_field_name("value")
    return None


def _is_literal(node) -> bool:
    return node is not None and node.type in ("string", "integer", "float", "true", "false", "none", "number",
                                              "template_string") and not any(
        child.type in ("interpolation", "template_substitution") for child in node.children)


def _python_rules(source: bytes, root, added: Set[int]) -> List[RuleMatch]:
    matches: List[RuleMatch] = []
    async_names: Set[str] = set()
    for node in _walk(root):
        if node.type == "function_definition" and _is_async_def(node):
            name = node.child_by_field_name("name")
            if name is not None:
                async_names.add(_text(source, name))

    for node in _walk(root):
        line = _line(node)
        if line not in added:
            continue
        kind = node.type

        if kind == "except_clause":
            named = [c for c in node.named_children if c.type != "comment"]
            block = named[-1] if named else None
            if len(named) == 1 and block is not None and block.type == "block":
                body = [c for c in block.named_children if c.type != "comment"]
                if len(body) == 1 and body[0].type == "pass_statement":
                    matches.append(RuleMatch(
                        "py.bare-except-pass", "bug", "medium", "confirmed_issue",
                        "Bare `except: pass` silently swallows every exception",
                        "A bare `except:` catches every exception, including KeyboardInterrupt and SystemExit, "
                        "and `pass` discards it, so failures in this block go unnoticed.",
                        "Catch the specific exception types expected here and log or handle them.",
                        line, _end_line(node)))

        elif kind == "comparison_operator":
            text = _text(source, node)
            if re.search(r"[!=]=\s*None\b", text):
                matches.append(RuleMatch(
                    "py.none-equality", "bug", "low", "confirmed_issue",
                    "Comparison with `None` uses `==`/`!=` instead of `is`",
                    "`== None` calls `__eq__`, which objects may override; identity comparison is the reliable check.",
                    "Use `is None` / `is not None`.", line, _end_line(node)))
            if "<=" in text and re.search(r"<=\s*len\(", text) and any(
                    a.type == "while_statement" for a in _ancestors(node)):
                matches.append(RuleMatch(
                    "py.off-by-one-len", "bug", "medium", "potential_risk",
                    "Loop condition `<= len(...)` may index one past the end",
                    "Indices of a sequence run from 0 to len - 1; a loop that continues while the index is "
                    "`<= len(...)` reaches len, which raises IndexError if used as an index.",
                    "Use `< len(...)` unless the extra iteration is intended.", line, _end_line(node)))

        elif kind in ("default_parameter", "typed_default_parameter"):
            value = node.child_by_field_name("value")
            if value is not None and value.type in ("list", "dictionary", "set"):
                matches.append(RuleMatch(
                    "py.mutable-default", "bug", "medium", "confirmed_issue",
                    "Mutable default argument is shared between calls",
                    "Default values are evaluated once, when the function is defined; this list/dict/set is "
                    "shared by every call that relies on the default, so mutations leak between calls.",
                    "Default to `None` and create the object inside the function.", line, _end_line(node)))

        elif kind == "subscript":
            value, index = node.child_by_field_name("value"), node.child_by_field_name("subscript")
            if value is not None and index is not None and index.type == "call":
                if re.fullmatch(r"len\(\s*" + re.escape(_text(source, value)) + r"\s*\)", _text(source, index)):
                    matches.append(RuleMatch(
                        "py.index-len", "bug", "high", "confirmed_issue",
                        "Indexing with `len(x)` is always out of range",
                        "The last valid index of a sequence is `len(x) - 1`; `x[len(x)]` raises IndexError.",
                        "Use `x[-1]` or `x[len(x) - 1]`.", line, _end_line(node)))

        elif kind == "call":
            function = node.child_by_field_name("function")
            if function is None:
                continue
            name = _text(source, function)
            arg = _first_arg(node)

            if name == "range" and arg is not None:
                args_text = _text(source, node.child_by_field_name("arguments"))
                if re.search(r"len\([^()]*\)\s*\+\s*1\s*\)\s*$", args_text):
                    matches.append(RuleMatch(
                        "py.off-by-one-range", "bug", "medium", "potential_risk",
                        "`range(len(x) + 1)` iterates one index past the end",
                        "The range includes `len(x)`, which is not a valid index of `x`; using the loop variable "
                        "as an index raises IndexError on the last iteration.",
                        "Use `range(len(x))` (or iterate the sequence directly) unless the extra value is intended.",
                        line, _end_line(node)))

            if name in ("eval", "exec") and arg is not None and not _is_literal(arg):
                matches.append(RuleMatch(
                    f"py.{name}", "security", "high", "potential_risk",
                    f"`{name}()` runs dynamically built code",
                    f"`{name}()` executes its argument as Python code. If any part of it can come from users, "
                    "requests or files, this is arbitrary code execution.",
                    "Avoid dynamic evaluation; parse the input (e.g. `ast.literal_eval`, `json.loads`) instead.",
                    line, _end_line(node)))

            if name in _SHELL_CALLS and arg is not None and not _is_literal(arg):
                confirmed = _py_dynamic_string(source, arg)
                matches.append(RuleMatch(
                    "py.shell-command", "security", "high", "confirmed_issue" if confirmed else "potential_risk",
                    f"Shell command built from dynamic data (`{name}`)",
                    f"`{name}` runs its argument through the system shell. "
                    + ("The command string is built by interpolation, so shell metacharacters in the data are "
                       "executed (command injection)." if confirmed else
                       "The command is not a constant; if it contains external input this allows command injection."),
                    "Use `subprocess.run([...], shell=False)` with an argument list.", line, _end_line(node)))

            if name in _SUBPROCESS_CALLS:
                shell = _keyword_value(source, node, "shell")
                if shell is not None and _text(source, shell) == "True" and arg is not None and not _is_literal(arg):
                    confirmed = _py_dynamic_string(source, arg)
                    matches.append(RuleMatch(
                        "py.subprocess-shell-true", "security", "high",
                        "confirmed_issue" if confirmed else "potential_risk",
                        "`shell=True` with a dynamically built command",
                        "With `shell=True` the command is interpreted by the shell. "
                        + ("It is built by string interpolation, so data containing `;`, `|` or `$()` runs "
                           "additional commands." if confirmed else
                           "It is not a constant; external input in it allows command injection."),
                        "Pass an argument list and drop `shell=True`.", line, _end_line(node)))

            if name.endswith((".execute", ".executemany", ".raw", ".exec_driver_sql")) and arg is not None \
                    and _py_dynamic_string(source, arg):
                matches.append(RuleMatch(
                    "py.sql-string-interpolation", "security", "high", "confirmed_issue",
                    "SQL statement built with string interpolation",
                    "The query text is assembled from values at runtime instead of using bound parameters; "
                    "values containing quotes change the statement (SQL injection).",
                    "Use parameter placeholders and pass the values separately.", line, _end_line(node)))

            if name in ("pickle.loads", "pickle.load", "cPickle.loads", "marshal.loads"):
                matches.append(RuleMatch(
                    "py.unsafe-deserialization", "security", "medium", "potential_risk",
                    f"`{name}` can execute code while deserializing",
                    "Unpickling data from an untrusted source can run arbitrary code.",
                    "Only unpickle trusted data; prefer JSON for external input.", line, _end_line(node)))

            if name == "yaml.load" and _keyword_value(source, node, "Loader") is None:
                matches.append(RuleMatch(
                    "py.yaml-load", "security", "medium", "potential_risk",
                    "`yaml.load` without an explicit safe loader",
                    "Depending on the PyYAML version and defaults, `yaml.load` can construct arbitrary objects.",
                    "Use `yaml.safe_load`.", line, _end_line(node)))

            verify = _keyword_value(source, node, "verify")
            if verify is not None and _text(source, verify) == "False" and re.match(r"^(requests|httpx)\.", name):
                matches.append(RuleMatch(
                    "py.tls-verify-disabled", "security", "medium", "confirmed_issue",
                    "TLS certificate verification disabled",
                    "`verify=False` accepts any certificate, allowing man-in-the-middle interception.",
                    "Remove `verify=False` or point `verify` at the correct CA bundle.", line, _end_line(node)))

            if _IO_CALL.search(name) and _in_loop(node, _PY_LOOPS, _PY_FUNCTION):
                matches.append(RuleMatch(
                    "py.io-in-loop", "performance", "medium", "potential_risk",
                    f"`{name}` called inside a loop (possible N+1 queries/requests)",
                    "A database query or network request inside a loop runs once per item; with many items "
                    "this multiplies latency and load.",
                    "Fetch the data for all items in one query/request before the loop, if possible.",
                    line, _end_line(node)))

            if name == "time.sleep" and _is_async_def(_enclosing_py_function(node)):
                matches.append(RuleMatch(
                    "py.blocking-sleep-in-async", "performance", "medium", "confirmed_issue",
                    "`time.sleep` blocks the event loop inside an async function",
                    "`time.sleep` blocks the whole event loop thread, stalling every other task.",
                    "Use `await asyncio.sleep(...)`.", line, _end_line(node)))

            callee = name.split(".")[-1]
            parent = node.parent
            if (callee in async_names and parent is not None and parent.type == "expression_statement"
                    and (name == callee or name.startswith(("self.", "cls.")))
                    and _is_async_def(_enclosing_py_function(node))):
                matches.append(RuleMatch(
                    "py.coroutine-not-awaited", "bug", "medium", "confirmed_issue",
                    f"Coroutine `{name}()` is called but never awaited",
                    f"`{callee}` is declared `async def` in this file. Calling it without `await` only creates a "
                    "coroutine object; its body never runs.",
                    f"Use `await {name}(...)` (or schedule it with `asyncio.create_task`).", line, _end_line(node)))
    return matches


def _js_rules(source: bytes, root, added: Set[int]) -> List[RuleMatch]:
    matches: List[RuleMatch] = []
    for node in _walk(root):
        line = _line(node)
        if line not in added:
            continue
        kind = node.type
        if kind == "call_expression":
            function = node.child_by_field_name("function")
            if function is None:
                continue
            name = _text(source, function)
            arg = _first_arg(node)
            if name == "eval" and arg is not None and not _is_literal(arg):
                matches.append(RuleMatch(
                    "js.eval", "security", "high", "potential_risk", "`eval()` runs dynamically built code",
                    "`eval` executes its argument as JavaScript; external input in it allows code injection.",
                    "Parse the data instead (e.g. `JSON.parse`).", line, _end_line(node)))
            if re.search(r"(^|\.)(exec|execSync)$", name) and arg is not None and _js_dynamic_string(source, arg):
                matches.append(RuleMatch(
                    "js.child-process-exec", "security", "high", "confirmed_issue",
                    "Shell command built with string interpolation",
                    "`exec` runs the command through a shell; interpolated data containing shell metacharacters "
                    "runs additional commands.",
                    "Use `execFile`/`spawn` with an argument array.", line, _end_line(node)))
            if re.search(r"\.(query|execute|raw|\$queryRawUnsafe|\$executeRawUnsafe)$", name) and arg is not None \
                    and _js_dynamic_string(source, arg):
                matches.append(RuleMatch(
                    "js.sql-string-interpolation", "security", "high", "confirmed_issue",
                    "SQL statement built with string interpolation",
                    "Values are interpolated into the query text instead of being bound as parameters (SQL injection).",
                    "Use placeholders and pass the values separately.", line, _end_line(node)))
            if (_IO_CALL.search(name) or re.search(r"(^|\.)(fetch|axios\.\w+)$", name)) and _in_loop(
                    node, _JS_LOOPS, _JS_FUNCTION):
                matches.append(RuleMatch(
                    "js.io-in-loop", "performance", "medium", "potential_risk",
                    f"`{name}` called inside a loop (possible N+1 queries/requests)",
                    "A request or query inside a loop runs once per item and, when awaited, serially.",
                    "Batch the request, or collect promises and use `Promise.all` where ordering allows.",
                    line, _end_line(node)))
        elif kind == "new_expression":
            constructor = node.child_by_field_name("constructor")
            if constructor is not None and _text(source, constructor) == "Function":
                matches.append(RuleMatch(
                    "js.new-function", "security", "high", "potential_risk", "`new Function()` compiles code at runtime",
                    "Like `eval`, building functions from strings allows code injection if the text is external.",
                    "Avoid runtime code generation.", line, _end_line(node)))
        elif kind == "assignment_expression":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is not None and left.type == "member_expression" and right is not None \
                    and re.search(r"\.(innerHTML|outerHTML)$", _text(source, left)) and not _is_literal(right):
                matches.append(RuleMatch(
                    "js.inner-html", "security", "medium", "potential_risk",
                    "HTML assigned from a non-constant value",
                    "Assigning to `innerHTML` parses the value as HTML; unescaped external data allows XSS.",
                    "Use `textContent`, or sanitize the HTML first.", line, _end_line(node)))
        elif kind == "jsx_attribute":
            if _text(source, node).startswith("dangerouslySetInnerHTML"):
                matches.append(RuleMatch(
                    "js.dangerously-set-inner-html", "security", "medium", "potential_risk",
                    "`dangerouslySetInnerHTML` renders raw HTML",
                    "React does not escape this HTML; unsanitized external data allows XSS.",
                    "Render text instead, or sanitize the HTML (e.g. DOMPurify) first.", line, _end_line(node)))
        elif kind == "binary_expression":
            text = _text(source, node)
            if re.search(r"<=\s*[\w.$]+\.length\b", text) and any(a.type == "for_statement" for a in _ancestors(node)):
                matches.append(RuleMatch(
                    "js.off-by-one-length", "bug", "medium", "potential_risk",
                    "Loop condition `<= x.length` reaches one past the last index",
                    "Array indices run from 0 to length - 1; `arr[arr.length]` is `undefined`.",
                    "Use `< x.length` unless the extra iteration is intended.", line, _end_line(node)))
        elif kind == "subscript_expression":
            obj, index = node.child_by_field_name("object"), node.child_by_field_name("index")
            if obj is not None and index is not None and _text(source, index) == f"{_text(source, obj)}.length":
                matches.append(RuleMatch(
                    "js.index-length", "bug", "high", "confirmed_issue", "Indexing with `x.length` is always out of range",
                    "The last element is at `x.length - 1`; `x[x.length]` is always `undefined`.",
                    "Use `x[x.length - 1]` or `x.at(-1)`.", line, _end_line(node)))
    return matches


def run_rules(language: str, tree, source: bytes, added_lines: Set[int]) -> List[RuleMatch]:
    if tree is None or not added_lines:
        return []
    root = tree.root_node
    if language == "python":
        found = _python_rules(source, root, added_lines)
    elif language in ("javascript", "typescript", "tsx"):
        found = _js_rules(source, root, added_lines)
    else:
        return []
    unique: Dict[tuple, RuleMatch] = {}
    for match in found:
        unique.setdefault((match.rule_id, match.start_line), match)
    return sorted(unique.values(), key=lambda m: (m.start_line, m.rule_id))


def secret_matches(text: str, added_lines: Set[int]) -> List[RuleMatch]:
    """Secrets introduced on added lines (values are never included in the result)."""
    matches: List[RuleMatch] = []
    for finding in scan_text(text):
        if finding.line not in added_lines:
            continue
        confirmed = finding.rule_id in _CONFIRMED_SECRET_RULES
        label = finding.rule_id.replace("_", " ")
        matches.append(RuleMatch(
            f"secret.{finding.rule_id}", "security", "critical" if confirmed else "high",
            "confirmed_issue" if confirmed else "potential_risk",
            f"Possible secret committed ({label})",
            "An added line matches the format of a credential. Anyone with read access to the repository "
            "history can use it; the value is redacted in this report and was not sent to the AI reviewers.",
            "Remove the value, rotate the credential, and load it from configuration or a secret store.",
            finding.line, finding.line))
    return matches
