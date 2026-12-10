"""Fixture repositories and helpers for the Phase 6 graph tests."""

from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.orm import aliased

from app.indexing.store import apply_snapshot
from app.models import CodeSymbol, Dependency, IndexedFile
from tests.test_store import file_data

C1, C2, C3 = "1" * 40, "2" * 40, "3" * 40

PY_FILES = {
    "pkg/__init__.py": "from .models import User\nfrom .util import *\n",
    "pkg/models.py": (
        "class Base:\n"
        "    def save(self):\n"
        "        return self.check()\n"
        "\n"
        "    def check(self):\n"
        "        return True\n"
        "\n"
        "\n"
        "class User(Base):\n"
        "    def check(self):\n"
        "        super().check()\n"
        "        return helper()\n"
        "\n"
        "    def rename(self, name):\n"
        "        return name\n"
    ),
    "pkg/util.py": (
        "def helper():\n"
        "    return 1\n"
        "\n"
        "\n"
        "def fmt(value):\n"
        "    return str(value)\n"
        "\n"
        "\n"
        "def recurse(n):\n"
        "    return recurse(n - 1) if n else 0\n"
    ),
    "pkg/other.py": "def helper():\n    return 2\n",
    "pkg/errors.py": "class AppError(Exception):\n    def __init__(self, msg):\n        super().__init__(msg)\n",
    "app/service.py": (
        "import pkg.util\n"
        "from pkg import User, helper as h\n"
        "from pkg.other import helper\n"
        "\n"
        "\n"
        "def run(obj, thing):\n"
        "    u = User()\n"
        "    u.rename('x')\n"
        "    h()\n"
        "    pkg.util.fmt(1)\n"
        "    helper()\n"
        "    missing_fn()\n"
        "    len([])\n"
        "    obj.check()\n"
        "    thing.rename('y')\n"
        "    getattr(obj, 'y')()\n"
    ),
    "app/a.py": "from app.b import g\n\n\ndef f():\n    return g()\n",
    "app/b.py": "from app.a import f\n\n\ndef g():\n    return 1\n\n\ndef loop():\n    return f()\n",
    "tests/test_util.py": "from pkg.util import fmt\n\n\ndef test_fmt():\n    assert fmt(1) == '1'\n",
}

TS_FILES = {
    "web/util.ts": "export function helper() {\n  return 1;\n}\n\nexport class Svc {\n  go() {\n    return 2;\n  }\n}\n",
    "web/index.ts": (
        "export * from './util';\n"
        "export { helper as aliasHelper } from './util';\n"
        "export { default as Widget } from './widget';\n"
    ),
    "web/widget.tsx": (
        "export default function Widget() {\n  return <Card />;\n}\n\nfunction Card() {\n  return null;\n}\n"
    ),
    "web/base.ts": (
        "export class BaseView {\n  render() {\n    return this.paint();\n  }\n\n  paint() {\n    return 0;\n  }\n}\n"
    ),
    "web/view.ts": (
        "import { BaseView } from './base';\n"
        "import { aliasHelper, Svc } from './index';\n"
        "import * as U from './util';\n"
        "import React from 'react';\n"
        "\n"
        "export class View extends BaseView implements IThing {\n"
        "  paint() {\n"
        "    super.paint();\n"
        "    aliasHelper();\n"
        "    U.helper();\n"
        "    const s = new Svc();\n"
        "    s.go();\n"
        "    React.useState(0);\n"
        "    return 1;\n"
        "  }\n"
        "}\n"
    ),
    "web/app.tsx": (
        "import Widget from './widget';\n"
        "import { Widget as W2 } from './index';\n"
        "\n"
        "export const App = () => <Widget />;\n"
        "export const App2 = () => <W2 />;\n"
    ),
}

LANG = {".py": "python", ".ts": "typescript", ".tsx": "tsx", ".js": "javascript"}


def language(path: str) -> str:
    return LANG["." + path.rsplit(".", 1)[-1]]


def snapshot(repo_id, files: Dict[str, str], commit: str):
    return [file_data(repo_id, path, language(path), text, commit, blob=f"{abs(hash(text)) % 10**40:040d}")
            for path, text in sorted(files.items())]


async def apply(session, repo_id, files: Dict[str, str], commit: str, *, changed: Optional[Sequence[str]] = None,
                deleted: Sequence[str] = ()):
    """Apply a snapshot; ``changed`` limits the upserts (incremental indexing)."""
    items = snapshot(repo_id, {p: t for p, t in files.items() if changed is None or p in changed}, commit)
    result = await apply_snapshot(session, repo_id, commit, items, list(deleted))
    await session.commit()
    return result


async def edges(session, repo_id, kinds=("CALLS", "INHERITS", "IMPLEMENTS")) -> Dict[Tuple[str, str, str, int], tuple]:
    """(source path, source name, target as written, line) -> (resolution, target key, candidates)."""
    source_file = aliased(IndexedFile)
    target_file = aliased(IndexedFile)
    rows = (await session.execute(
        select(source_file.file_path, Dependency.source_name, Dependency.target_name, Dependency.line,
               Dependency.resolution, Dependency.target_path, Dependency.target_qualified_name,
               Dependency.candidates, Dependency.confidence, CodeSymbol.qualified_name, target_file.file_path)
        .join(source_file, source_file.id == Dependency.source_file_id)
        .outerjoin(CodeSymbol, CodeSymbol.id == Dependency.target_symbol_id)
        .outerjoin(target_file, target_file.id == CodeSymbol.file_id)
        .where(Dependency.repository_id == repo_id, Dependency.relationship_type.in_(kinds))
    )).all()
    out = {}
    for path, source, target, line, resolution, t_path, t_qname, candidates, confidence, sym_q, sym_path in rows:
        key = f"{sym_path}::{sym_q}" if sym_q else None
        # The stored stable identity must agree with the live symbol row.
        if key:
            assert key == f"{t_path}::{t_qname}", (key, t_path, t_qname)
        out[(path, source, target, line)] = (resolution, key, tuple(candidates or ()), confidence)
    return out


def find(all_edges, path: str, caller: str, callee: str) -> tuple:
    matches = [v for (p, c, t, _), v in all_edges.items() if p == path and c == caller and t == callee]
    assert len(matches) == 1, (path, caller, callee, matches)
    return matches[0]


def normalized(all_edges) -> List[tuple]:
    return sorted((k, v[:3]) for k, v in all_edges.items())
