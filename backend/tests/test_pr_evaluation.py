"""Phase 5 evaluation cases (deterministic pipeline, no LLM).

Each case is a small, realistic PR. We check that the expected problem is reported
with the right category, kind and location, and — just as important — that a clean
refactor produces no confirmed findings. The AI layer only adds or corroborates
findings after validation, so these cases measure the floor of what is reported.
"""

from typing import Dict

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models import Finding, PRAnalysis
from app.pr_analysis.runner import run_pr_analysis
from tests.pr_helpers import FakePRGitHub, make_analysis, make_pr, reviewer_factory
from tests.rag_helpers import index_repository, make_repo


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)


async def analyse(db_session, session_factory, base: Dict[str, str], head: Dict[str, str]):
    _, repo, _ = await make_repo(db_session)
    await index_repository(db_session, repo, base, embed=False)
    pr = await make_pr(db_session, repo)
    analysis = await make_analysis(db_session, pr)
    outcome = await run_pr_analysis(str(analysis.id), session_factory, FakePRGitHub(base, head),
                                    reviewer_factory(None))
    assert outcome.status == "completed", outcome
    async with session_factory() as s:
        findings = (await s.execute(select(Finding).where(Finding.pr_analysis_id == analysis.id))).scalars().all()
        row = await s.get(PRAnalysis, analysis.id)
    return findings, row


def line_of(text: str, needle: str) -> int:
    return next(i for i, line in enumerate(text.split("\n"), 1) if needle in line)


@pytest.mark.asyncio
async def test_case_off_by_one(db_session, session_factory):
    base = {"app/pages.py": "def last_page(pages):\n    return pages[len(pages) - 1]\n",
            "tests/test_pages.py": "from app.pages import last_page\n\ndef test_last():\n    assert last_page([1]) == 1\n"}
    head = dict(base)
    head["app/pages.py"] = "def last_page(pages):\n    return pages[len(pages)]\n"
    findings, _ = await analyse(db_session, session_factory, base, head)
    bugs = [f for f in findings if f.category == "bug"]
    assert len(bugs) == 1 and bugs[0].rule_id == "py.index-len"
    assert bugs[0].start_line == line_of(head["app/pages.py"], "pages[len(pages)]")


@pytest.mark.asyncio
async def test_case_shell_injection(db_session, session_factory):
    base = {"app/backup.py": "import subprocess\n\n\ndef backup(name):\n    subprocess.run(['tar', 'czf', name])\n"}
    head = {"app/backup.py": "import subprocess\n\n\ndef backup(name):\n"
                             "    subprocess.run(f'tar czf {name}.tgz {name}', shell=True)\n"}
    findings, _ = await analyse(db_session, session_factory, base, head)
    security = [f for f in findings if f.category == "security"]
    assert [f.rule_id for f in security] == ["py.subprocess-shell-true"]
    assert security[0].kind == "confirmed_issue" and security[0].severity in ("high", "critical")


@pytest.mark.asyncio
async def test_case_n_plus_one(db_session, session_factory):
    base = {"app/report.py": "def totals(db, user_ids):\n"
                             "    rows = db.execute(select_orders(user_ids))\n"
                             "    return rows\n"}
    head = {"app/report.py": "def totals(db, user_ids):\n"
                             "    result = []\n"
                             "    for uid in user_ids:\n"
                             "        result.append(db.execute(select_orders([uid])))\n"
                             "    return result\n"}
    findings, _ = await analyse(db_session, session_factory, base, head)
    perf = [f for f in findings if f.category == "performance"]
    assert [f.rule_id for f in perf] == ["py.io-in-loop"]
    assert perf[0].kind == "potential_risk"  # loop bounds are unknown statically


@pytest.mark.asyncio
async def test_case_removed_exported_function(db_session, session_factory):
    base = {"web/format.ts": "export function formatDate(d: Date): string {\n  return d.toISOString();\n}\n\n"
                             "export function formatName(n: string): string {\n  return n.trim();\n}\n",
            "web/view.ts": "import { formatDate } from './format';\n\nexport const show = (d: Date) => formatDate(d);\n"}
    head = dict(base)
    head["web/format.ts"] = "export function formatName(n: string): string {\n  return n.trim();\n}\n"
    findings, _ = await analyse(db_session, session_factory, base, head)
    breaking = [f for f in findings if f.category == "breaking_change"]
    assert [(f.rule_id, f.kind, f.side) for f in breaking] == [("api.removed_symbol", "confirmed_issue", "base")]
    assert "web/view.ts" in breaking[0].description
    # The removal is reported once, as a breaking change, not repeated as a regression risk.
    assert not [f for f in findings if f.category == "regression" and f.symbol == "formatDate"]


@pytest.mark.asyncio
async def test_case_missing_tests(db_session, session_factory):
    base = {"app/pricing.py": "def price(x):\n    return x\n",
            "tests/test_pricing.py": "from app.pricing import price\n\ndef test_price():\n    assert price(1) == 1\n"}
    head = dict(base)
    head["app/pricing.py"] = "def price(x):\n    return x\n\n\ndef discount(x, pct):\n    return x * (1 - pct)\n"
    findings, _ = await analyse(db_session, session_factory, base, head)
    missing = [f for f in findings if f.category == "missing_test"]
    assert [f.symbol for f in missing] == ["discount"]
    assert missing[0].kind == "potential_risk"


@pytest.mark.asyncio
async def test_case_clean_refactor_has_no_confirmed_findings(db_session, session_factory):
    base = {"app/users.py": "def full_name(user):\n    first = user.first.strip()\n    last = user.last.strip()\n"
                            "    return first + ' ' + last\n",
            "tests/test_users.py": "from app.users import full_name\n\ndef test_full_name():\n    pass\n"}
    head = {"app/users.py": "def _clean(value):\n    return value.strip()\n\n\n"
                            "def full_name(user):\n    return f\"{_clean(user.first)} {_clean(user.last)}\"\n",
            "tests/test_users.py": "from app.users import full_name\n\ndef test_full_name():\n"
                                   "    assert full_name(type('U', (), {'first': ' a', 'last': 'b '})) == 'a b'\n"}
    findings, row = await analyse(db_session, session_factory, base, head)
    assert [f for f in findings if f.kind == "confirmed_issue"] == []
    assert not [f for f in findings if f.category in ("bug", "security", "performance", "breaking_change")]
    assert row.risk_level == "low"


# ------------------------------------------------------------------ Phase 6: dependency graph cases

@pytest.mark.asyncio
async def test_case_graph_finds_module_attribute_call_site(db_session, session_factory):
    """`import app.billing` + `app.billing.charge(...)`: no importer names `charge`, but the
    graph resolves the call, so the signature change is a confirmed issue with its call site."""
    base = {"app/billing.py": "def charge(amount):\n    return amount\n",
            "app/checkout.py": "import app.billing\n\n\ndef pay(total):\n    return app.billing.charge(total)\n"}
    head = dict(base)
    head["app/billing.py"] = "def charge(amount, currency):\n    return amount\n"
    findings, row = await analyse(db_session, session_factory, base, head)
    breaking = [f for f in findings if f.category == "breaking_change"]
    assert len(breaking) == 1 and breaking[0].kind == "confirmed_issue"
    assert "`pay` (app/checkout.py:5)" in breaking[0].description
    assert row.stats["graph"]["used"]


@pytest.mark.asyncio
async def test_case_inferred_caller_stays_a_potential_risk(db_session, session_factory):
    """A call through an untyped parameter is only *inferred*: reported as possible, never confirmed."""
    base = {"app/store.py": "class Store:\n    def flush_all(self, force):\n        return force\n",
            "app/jobs.py": "def nightly(store):\n    return store.flush_all(True)\n"}
    head = dict(base)
    head["app/store.py"] = "class Store:\n    def flush_all(self, force, wait):\n        return force\n"
    findings, _ = await analyse(db_session, session_factory, base, head)
    breaking = [f for f in findings if f.category == "breaking_change"]
    assert len(breaking) == 1 and breaking[0].kind == "potential_risk"
    assert "possible call site(s)" in breaking[0].description and "`nightly` (app/jobs.py:2)" in breaking[0].description
    assert "not confirmed" in breaking[0].description
