"""Phase 6 M1: call-site and heritage extraction."""

from app.graph import extract
from app.indexing.parsing import parse_source

PYTHON = '''import importlib
from .helpers import load as ld
import pkg.util


class Base:
    def run(self):
        return self.step()

    @classmethod
    def make(cls):
        return cls.build()


class Child(Base, Generic[T], metaclass=Meta):
    @staticmethod
    @app.get("/x")
    def step(self):
        super().step()
        svc = Service()
        svc.save()
        ld(1)
        pkg.util.go()
        getattr(obj, "handler")()
        importlib.import_module("plugins.extra")
        __import__("legacy")

        def inner():
            return helper()

        return inner()


@decorate
def top():
    print(len([]))
'''

TSX = '''import Foo, { bar as baz } from './foo';
import * as ns from '@/ns';
const lazy = require('./lazy');

@Component({ selector: 'x' })
export class Widget extends Base<T> implements Panel, Other {
  @Input() size = 1;
  constructor() { super(); }
  render() {
    super.render();
    this.update();
    const svc = new Service();
    svc.save();
    baz();
    ns.util.run();
    maybe?.call();
    handlers[name]();
    import(dynamicPath);
    import('./static');
    require(variable);
    return <Foo.Panel><Card size={1} /><div /></Foo.Panel>;
  }
}

interface Shape extends Base2<T>, Named {}

export const App = () => <Widget />;
'''


def _sites(result):
    return {(c.callee, c.form, c.caller) for c in result.calls}


def test_python_call_forms_and_enclosing_symbols():
    result = parse_source("pkg/mod.py", "python", PYTHON)
    sites = _sites(result)
    assert ("self.step", "self", "Base.run") in sites
    assert ("cls.build", "self", "Base.make") in sites
    assert ("super.step", "super", "Child.step") in sites
    assert ("Service", "call", "Child.step") in sites           # instantiation is a call in Python
    assert ("svc.save", "method", "Child.step") in sites
    assert ("ld", "call", "Child.step") in sites
    assert ("pkg.util.go", "method", "Child.step") in sites
    assert ("helper", "call", "Child.step.inner") in sites      # nested function is its own scope
    assert ("inner", "call", "Child.step") in sites
    assert ("print", "call", "top") in sites and ("len", "call", "top") in sites
    # Decorators run in the scope around the definition they decorate.
    assert ("staticmethod", "decorator", "Child") in sites
    assert ("app.get", "decorator", "Child") in sites
    assert ("decorate", "decorator", None) in sites
    assert ("classmethod", "decorator", "Base") in sites


def test_python_dynamic_calls_bindings_and_receiver_types():
    result = parse_source("pkg/mod.py", "python", PYTHON)
    by_callee = {c.callee: c for c in result.calls}
    getattr_site = next(c for c in result.calls if c.form == "dynamic")
    assert getattr_site.dynamic and getattr_site.argument == "handler"
    dynamic_imports = {c.callee: c.argument for c in result.calls if c.form == "dynamic_import"}
    assert dynamic_imports == {"importlib.import_module": "plugins.extra", "__import__": "legacy"}
    assert by_callee["ld"].binding == "ld"
    assert by_callee["pkg.util.go"].binding == "pkg" and by_callee["pkg.util.go"].receiver == "pkg"
    assert by_callee["svc.save"].receiver_type == "Service"
    assert by_callee["helper"].binding is None


def test_python_positions_are_one_based():
    result = parse_source("m.py", "python", "def f():\n    g(1)\n")
    (site,) = result.calls
    assert (site.line, site.column, site.caller) == (2, 5, "f")


def test_python_heritage_skips_keywords_and_generic_arguments():
    result = parse_source("pkg/mod.py", "python", PYTHON)
    assert [(h.symbol, h.base, h.kind) for h in result.heritage] == [
        ("Child", "Base", "extends"), ("Child", "Generic", "extends")]


def test_typescript_call_forms():
    result = parse_source("src/widget.tsx", "tsx", TSX)
    sites = _sites(result)
    assert ("super", "super", "Widget.constructor") in sites
    assert ("super.render", "super", "Widget.render") in sites
    assert ("this.update", "self", "Widget.render") in sites
    assert ("Service", "new", "Widget.render") in sites
    assert ("svc.save", "method", "Widget.render") in sites
    assert ("baz", "call", "Widget.render") in sites
    assert ("ns.util.run", "method", "Widget.render") in sites
    assert ("maybe.call", "method", "Widget.render") in sites
    assert ("Foo.Panel", "jsx", "Widget.render") in sites
    assert ("Card", "jsx", "Widget.render") in sites
    assert ("Widget", "jsx", "App") in sites
    assert ("Component", "decorator", None) in sites   # class decorator runs at module level
    assert ("Input", "decorator", "Widget") in sites   # member decorator runs in the class
    assert not any(c.callee == "div" for c in result.calls)  # intrinsic elements are not components


def test_typescript_dynamic_and_import_like_calls():
    result = parse_source("src/widget.tsx", "tsx", TSX)
    dynamic = [(c.callee, c.form) for c in result.calls if c.dynamic]
    assert ("import(...)", "dynamic_import") in dynamic
    assert ("require(...)", "dynamic_import") in dynamic
    assert ("handlers[name]", "dynamic") in dynamic
    # Literal specifiers are already recorded as IMPORTS, not as call sites.
    assert not any(c.callee in ("import('./static')", "require") for c in result.calls if not c.dynamic)
    by_callee = {c.callee: c for c in result.calls}
    assert by_callee["svc.save"].receiver_type == "Service"
    assert by_callee["baz"].binding == "baz" and by_callee["ns.util.run"].binding == "ns"
    assert by_callee["Foo.Panel"].binding == "Foo"


def test_typescript_heritage_extends_implements_and_interfaces():
    result = parse_source("src/widget.tsx", "tsx", TSX)
    assert [(h.symbol, h.base, h.kind) for h in result.heritage] == [
        ("Widget", "Base", "extends"), ("Widget", "Panel", "implements"), ("Widget", "Other", "implements"),
        ("Shape", "Base2", "extends"), ("Shape", "Named", "extends")]


def test_javascript_extends_expression_and_commonjs():
    source = "const Base = require('./base');\nclass A extends Base { go() { return helper(this.x); } }\n"
    result = parse_source("lib/a.js", "javascript", source)
    assert [(h.symbol, h.base) for h in result.heritage] == [("A", "Base")]
    assert ("helper", "call", "A.go") in _sites(result)
    assert not any(c.callee == "require" for c in result.calls)


def test_long_callee_is_truncated(monkeypatch):
    name = "a" * 400
    result = parse_source("m.py", "python", f"{name}()\n")
    assert len(result.calls[0].callee) == extract.MAX_CALLEE_CHARS


def test_call_site_limit_flags_truncation(monkeypatch):
    monkeypatch.setattr(extract, "MAX_CALL_SITES", 3)
    result = parse_source("m.py", "python", "".join(f"f{i}()\n" for i in range(10)))
    assert len(result.calls) == 3 and result.calls_truncated


def test_malformed_code_keeps_valid_sites():
    result = parse_source("m.py", "python", "def f(:\n    g()\n\ndef h():\n    k()\n")
    assert result.has_errors
    assert any(c.callee == "k" and c.caller == "h" for c in result.calls)
    broken_ts = parse_source("a.ts", "typescript", "class { m( { this.x(; } }\nfoo();\n")
    assert any(c.callee == "foo" for c in broken_ts.calls)
