"""Phase 6 M2: resolution, incremental graph maintenance and graph status."""

import pytest
from sqlalchemy import select

import app.indexing.store as store
from app.graph import build
from app.models import IndexedFile, Repository
from tests.graph_helpers import C1, C2, C3, PY_FILES, TS_FILES, apply, edges, find, normalized
from tests.test_store import backend, make_repo, postgres_schema, session  # noqa: F401 (fixtures)

pytestmark = pytest.mark.asyncio
FILES = {**PY_FILES, **TS_FILES}


async def test_python_resolution_cases(session):
    repo_id = await make_repo(session)
    await apply(session, repo_id, FILES, C1)
    e = await edges(session, repo_id)
    svc = "app/service.py"
    assert find(e, svc, "run", "User")[:2] == ("resolved", "pkg/models.py::User")  # through pkg/__init__ re-export
    assert find(e, svc, "run", "u.rename")[:2] == ("resolved", "pkg/models.py::User.rename")
    assert find(e, svc, "run", "u.rename")[3] == "medium"  # constructor assigned in the same scope
    assert find(e, svc, "run", "h")[:2] == ("resolved", "pkg/util.py::helper")  # alias + star import in __init__
    assert find(e, svc, "run", "pkg.util.fmt")[:2] == ("resolved", "pkg/util.py::fmt")
    # Same name in two modules: the import decides.
    assert find(e, svc, "run", "helper")[:2] == ("resolved", "pkg/other.py::helper")
    assert find(e, svc, "run", "missing_fn")[0] == "unresolved"
    assert find(e, svc, "run", "len")[0] == "external"
    assert find(e, svc, "run", "obj.check")[0] == "ambiguous"
    assert find(e, svc, "run", "obj.check")[2] == ("pkg/models.py::Base.check", "pkg/models.py::User.check")
    inferred = find(e, svc, "run", "thing.rename")
    assert inferred[:2] == ("inferred", "pkg/models.py::User.rename") and inferred[3] == "low"
    assert any(v[0] == "dynamic" for (p, c, t, _), v in e.items() if p == svc and t.startswith("getattr"))

    models = "pkg/models.py"
    assert find(e, models, "Base.save", "self.check")[:2] == ("resolved", "pkg/models.py::Base.check")
    assert find(e, models, "User.check", "super.check")[:2] == ("resolved", "pkg/models.py::Base.check")
    assert find(e, "pkg/errors.py", "AppError", "Exception")[0] == "external"
    assert find(e, "pkg/errors.py", "AppError.__init__", "super.__init__")[0] == "external"  # base outside the repo
    # `helper` is not imported in models.py: never matched to a same-named function elsewhere.
    assert find(e, models, "User.check", "helper")[0] == "unresolved"
    assert find(e, models, "User", "Base")[:2] == ("resolved", "pkg/models.py::Base")  # INHERITS
    assert find(e, "pkg/util.py", "recurse", "recurse")[:2] == ("resolved", "pkg/util.py::recurse")
    assert find(e, "app/b.py", "loop", "f")[:2] == ("resolved", "app/a.py::f")  # circular imports are fine
    assert find(e, "tests/test_util.py", "test_fmt", "fmt")[:2] == ("resolved", "pkg/util.py::fmt")


async def test_method_calls_on_expression_receivers_are_inferred(session):
    """`get_store().scheme()` and `items[0].scheme()` have unknown receivers, like an untyped local:
    they get the same possible-caller inference and are never confirmed (found validating civiclens)."""
    files = {
        "m.py": "class Store:\n    def scheme(self):\n        return 1\n\n\ndef get_store():\n    return Store()\n",
        "u.py": ("from m import get_store\n\n\ndef use(items):\n    get_store().scheme()\n"
                 "    items[0].scheme()\n    get_store().get('x')\n    get_store().nothing_defines_this()\n"),
        "web/s.ts": "export class Svc {\n  go() {\n    return 1;\n  }\n}\n",
        "web/u.ts": "import { make } from './m';\n\nexport function use() {\n  return make().go();\n}\n",
    }
    repo_id = await make_repo(session)
    await apply(session, repo_id, files, C1)
    e = await edges(session, repo_id)
    receivers = {v[:2] for (p, c, t, _), v in e.items() if (p, c, t) == ("u.py", "use", "get_store")}
    assert receivers == {("resolved", "m.py::get_store")}  # the receiver call itself stays confirmed
    for callee in ("get_store().scheme", "items[0].scheme"):
        assert find(e, "u.py", "use", callee)[:2] == ("inferred", "m.py::Store.scheme"), callee
        assert find(e, "u.py", "use", callee)[3] == "low"
    assert find(e, "u.py", "use", "get_store().get")[0] == "unresolved"  # generic names are never inferred
    assert find(e, "u.py", "use", "get_store().nothing_defines_this")[0] == "unresolved"
    assert find(e, "web/u.ts", "use", "make().go")[:2] == ("inferred", "web/s.ts::Svc.go")


async def test_typescript_resolution_cases(session):
    repo_id = await make_repo(session)
    await apply(session, repo_id, FILES, C1)
    e = await edges(session, repo_id)
    view = "web/view.ts"
    assert find(e, view, "View", "BaseView")[:2] == ("resolved", "web/base.ts::BaseView")
    assert find(e, view, "View", "IThing")[0] == "unresolved"  # IMPLEMENTS of an undeclared interface
    assert find(e, view, "View.paint", "super.paint")[:2] == ("resolved", "web/base.ts::BaseView.paint")
    assert find(e, view, "View.paint", "aliasHelper")[:2] == ("resolved", "web/util.ts::helper")  # aliased re-export
    assert find(e, view, "View.paint", "U.helper")[:2] == ("resolved", "web/util.ts::helper")  # namespace import
    assert find(e, view, "View.paint", "Svc")[:2] == ("resolved", "web/util.ts::Svc")  # export * barrel
    assert find(e, view, "View.paint", "s.go")[:2] == ("resolved", "web/util.ts::Svc.go")
    assert find(e, view, "View.paint", "React.useState")[0] == "external"
    assert find(e, "web/base.ts", "BaseView.render", "this.paint")[:2] == ("resolved", "web/base.ts::BaseView.paint")
    assert find(e, "web/app.tsx", "App", "Widget")[:2] == ("resolved", "web/widget.tsx::Widget")  # default import
    assert find(e, "web/app.tsx", "App2", "W2")[:2] == ("resolved", "web/widget.tsx::Widget")  # re-exported default
    assert find(e, "web/widget.tsx", "Widget", "Card")[:2] == ("resolved", "web/widget.tsx::Card")


async def test_export_star_cycles_terminate(session):
    repo_id = await make_repo(session)
    files = {
        "a.ts": "export * from './b';\nexport function fromA() { return 1; }\n",
        "b.ts": "export * from './a';\n",
        "c.ts": "import { fromA, nowhere } from './b';\nexport function use() { fromA(); nowhere(); }\n",
    }
    await apply(session, repo_id, files, C1)
    e = await edges(session, repo_id)
    assert find(e, "c.ts", "use", "fromA")[:2] == ("resolved", "a.ts::fromA")
    assert find(e, "c.ts", "use", "nowhere")[0] == "unresolved"
    repo = await session.get(Repository, repo_id)
    assert ["a.ts", "b.ts"] in repo.graph_stats["import_cycles"]


async def test_graph_status_stats_and_test_flags(session):
    repo_id = await make_repo(session)
    await apply(session, repo_id, FILES, C1)
    repo = await session.get(Repository, repo_id)
    assert (repo.graph_status, repo.graph_version, repo.graph_commit_sha) == ("ready", build.EXTRACTION_VERSION, C1)
    stats = repo.graph_stats
    assert stats["mode"] == "full" and stats["files"] == len(FILES) and stats["test_files"] == 1
    assert stats["edges"]["CALLS"]["resolved"] > 15
    assert {"unresolved", "external", "ambiguous", "inferred", "dynamic"} <= set(stats["edges"]["CALLS"])
    assert ["app/a.py", "app/b.py"] in stats["import_cycles"]
    is_test = dict((await session.execute(
        select(IndexedFile.file_path, IndexedFile.is_test).where(IndexedFile.repository_id == repo_id))).all())
    assert is_test["tests/test_util.py"] and not is_test["pkg/util.py"]


async def _full_rebuild(session, files, commit, n):
    other = await make_repo(session, n)
    await apply(session, other, files, commit)
    return normalized(await edges(session, other))


async def test_incremental_update_equals_full_rebuild(session, monkeypatch):
    # The fixture is small: without this every change would exceed the full-rebuild threshold.
    monkeypatch.setattr(build, "INCREMENTAL_THRESHOLD", 1.0)
    repo_id = await make_repo(session)
    await apply(session, repo_id, FILES, C1)

    # v2: helper renamed (callers via the barrel/star import lose it), a new module adds
    # `missing_fn` (still unresolved: nothing imports it), a new method makes `rename`
    # ambiguous, and the TS base class loses `paint`.
    v2 = dict(FILES)
    v2["pkg/util.py"] = PY_FILES["pkg/util.py"].replace("def helper", "def helper2")
    v2["pkg/extra.py"] = "def missing_fn():\n    return 0\n\n\nclass Other:\n    def rename(self):\n        return 1\n"
    v2["web/base.ts"] = "export class BaseView {\n  render() {\n    return this.paint();\n  }\n}\n"
    await apply(session, repo_id, v2, C2, changed=["pkg/util.py", "pkg/extra.py", "web/base.ts"])
    repo = await session.get(Repository, repo_id)
    assert repo.graph_stats["mode"] == "incremental" and repo.graph_commit_sha == C2
    incremental = await edges(session, repo_id)
    assert normalized(incremental) == await _full_rebuild(session, v2, C2, 2)
    assert find(incremental, "app/service.py", "run", "h")[0] == "unresolved"
    assert find(incremental, "app/service.py", "run", "missing_fn")[0] == "unresolved"
    assert find(incremental, "app/service.py", "run", "thing.rename")[0] == "ambiguous"
    assert find(incremental, "web/view.ts", "View.paint", "super.paint")[0] == "unresolved"

    # v3: delete a module and rename another (delete + add), then fix the import.
    v3 = {p: t for p, t in v2.items() if p not in ("pkg/other.py", "pkg/util.py")}
    v3["pkg/utils2.py"] = v2["pkg/util.py"]
    v3["pkg/__init__.py"] = "from .models import User\nfrom .utils2 import *\n"
    v3["app/service.py"] = PY_FILES["app/service.py"].replace("import pkg.util", "import pkg.utils2").replace(
        "pkg.util.fmt", "pkg.utils2.fmt").replace("from pkg.other import helper\n", "")
    v3["tests/test_util.py"] = PY_FILES["tests/test_util.py"].replace("pkg.util", "pkg.utils2")
    await apply(session, repo_id, v3, C3, changed=["pkg/utils2.py", "pkg/__init__.py", "app/service.py",
                                                     "tests/test_util.py"],
                deleted=["pkg/other.py", "pkg/util.py"])
    incremental = await edges(session, repo_id)
    assert normalized(incremental) == await _full_rebuild(session, v3, C3, 3)
    assert find(incremental, "app/service.py", "run", "pkg.utils2.fmt")[:2] == ("resolved", "pkg/utils2.py::fmt")
    assert find(incremental, "app/service.py", "run", "helper")[0] == "unresolved"
    assert find(incremental, "tests/test_util.py", "test_fmt", "fmt")[:2] == ("resolved", "pkg/utils2.py::fmt")


async def test_unchanged_inbound_edges_follow_a_changed_target_file(session, monkeypatch):
    monkeypatch.setattr(build, "INCREMENTAL_THRESHOLD", 1.0)
    repo_id = await make_repo(session)
    await apply(session, repo_id, FILES, C1)
    v2 = dict(FILES)
    v2["pkg/util.py"] = "# moved down\n\n" + PY_FILES["pkg/util.py"]  # symbols get new ids and lines
    await apply(session, repo_id, v2, C2, changed=["pkg/util.py"])
    repo = await session.get(Repository, repo_id)
    assert repo.graph_stats["mode"] == "incremental"
    e = await edges(session, repo_id)
    assert find(e, "app/service.py", "run", "pkg.util.fmt")[:2] == ("resolved", "pkg/util.py::fmt")
    assert find(e, "tests/test_util.py", "test_fmt", "fmt")[:2] == ("resolved", "pkg/util.py::fmt")


async def test_graph_failure_rolls_back_the_whole_snapshot(session, monkeypatch):
    repo_id = await make_repo(session)
    await apply(session, repo_id, FILES, C1)
    before = normalized(await edges(session, repo_id))

    async def boom(*args, **kwargs):
        raise RuntimeError("graph build failed")

    monkeypatch.setattr(store, "update_graph", boom)
    v2 = dict(FILES)
    v2["pkg/util.py"] = PY_FILES["pkg/util.py"].replace("def fmt", "def fmt2")
    with pytest.raises(RuntimeError):
        await apply(session, repo_id, v2, C2, changed=["pkg/util.py"])
    await session.rollback()
    session.expire_all()
    repo = await session.get(Repository, repo_id)
    assert repo.graph_commit_sha == C1 and repo.last_indexed_commit == C1
    assert normalized(await edges(session, repo_id)) == before


async def test_snapshot_without_call_sites_needs_rebuild(session):
    """A repository indexed before Phase 6 stays needs_rebuild until every file is re-parsed."""
    repo_id = await make_repo(session)
    await apply(session, repo_id, FILES, C1)
    repo = await session.get(Repository, repo_id)
    repo.graph_status, repo.graph_version = "needs_rebuild", None  # as migration 007 leaves old snapshots
    await session.commit()
    v2 = dict(FILES)
    v2["pkg/other.py"] = "def helper():\n    return 3\n"
    await apply(session, repo_id, v2, C2, changed=["pkg/other.py"])
    repo = await session.get(Repository, repo_id)
    assert repo.graph_status == "needs_rebuild" and repo.graph_commit_sha == C2
    await apply(session, repo_id, v2, C3)  # force-full re-parse
    repo = await session.get(Repository, repo_id)
    assert (repo.graph_status, repo.graph_version) == ("ready", build.EXTRACTION_VERSION)


async def test_resolver_version_change_triggers_full_resolution(session, monkeypatch):
    repo_id = await make_repo(session)
    await apply(session, repo_id, FILES, C1)
    monkeypatch.setattr(build, "RESOLVER_VERSION", build.RESOLVER_VERSION + 1)
    v2 = dict(FILES)
    v2["pkg/other.py"] = "def helper():\n    return 3\n"
    await apply(session, repo_id, v2, C2, changed=["pkg/other.py"])
    repo = await session.get(Repository, repo_id)
    assert repo.graph_stats["mode"] == "full" and repo.graph_stats["resolver_version"] == build.RESOLVER_VERSION


async def test_large_change_falls_back_to_full_resolution(session, monkeypatch):
    monkeypatch.setattr(build, "INCREMENTAL_THRESHOLD", 0.2)
    repo_id = await make_repo(session)
    await apply(session, repo_id, FILES, C1)
    v2 = dict(FILES)
    v2["pkg/util.py"] = PY_FILES["pkg/util.py"] + "\n\ndef extra():\n    return 3\n"
    await apply(session, repo_id, v2, C2, changed=["pkg/util.py"])  # 4 of 14 files affected
    repo = await session.get(Repository, repo_id)
    assert repo.graph_stats["mode"] == "full"
