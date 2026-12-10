"""Phase 6 M5: dependency-graph evidence in pull request analyses."""

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.indexing.chunking import chunk_file
from app.indexing.parsing import parse_file
from app.indexing.store import FileIndexData, apply_snapshot
from app.models import Finding, ImpactRelationship, PRAnalysis, Repository
from app.pr_analysis.graph_impact import describe_call_sites, git_blob_sha, load_graph_evidence
from app.pr_analysis.risk import assess_risk
from app.pr_analysis.runner import run_pr_analysis
from tests.graph_helpers import C1, PY_FILES, apply
from tests.pr_helpers import FakePRGitHub, blob_sha, make_analysis, make_pr
from tests.rag_helpers import index_repository, make_repo
from tests.test_pr_workflow import BASE, HEAD
from tests.test_store import make_repo as make_store_repo

COMMIT = "c" * 40  # the PR helpers' merge base


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)


def test_git_blob_sha_matches_git():
    assert git_blob_sha("hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"  # `git hash-object`
    assert git_blob_sha("x") == blob_sha("x")


async def index_like_github(session, repo, files, commit=COMMIT):
    """Index with real git blob SHAs, as the indexer stores them from GitHub."""
    data = []
    for path, text in files.items():
        parsed = parse_file(path, "python", text)
        chunks = chunk_file(parsed, repository_id=repo.id, commit_sha=commit)
        data.append(FileIndexData(path=path, blob_sha=git_blob_sha(text), language="python", size_bytes=len(text),
                                  parse=parsed.result, chunks=chunks, embedding_keys=[None] * len(chunks)))
    await apply_snapshot(session, repo.id, commit, data, [])
    repo.last_indexed_commit = commit
    await session.commit()


async def run(db_session, session_factory, index, mutate=None):
    _, repo, _ = await make_repo(db_session)
    await index(db_session, repo, BASE)
    if mutate:
        await mutate(db_session, repo)
    pr = await make_pr(db_session, repo)
    analysis = await make_analysis(db_session, pr)
    outcome = await run_pr_analysis(str(analysis.id), session_factory, FakePRGitHub(BASE, HEAD))
    assert outcome.status == "completed", outcome
    async with session_factory() as s:
        row = await s.get(PRAnalysis, analysis.id)
        findings = (await s.execute(select(Finding).where(Finding.pr_analysis_id == analysis.id))).scalars().all()
        rows = (await s.execute(select(ImpactRelationship).where(
            ImpactRelationship.pr_analysis_id == analysis.id))).scalars().all()
    return repo, row, findings, rows


def by_rule(findings, prefix):
    return [f for f in findings if (f.rule_id or "").startswith(prefix)]


@pytest.mark.asyncio
async def test_graph_call_sites_feed_findings_risk_and_snapshot(db_session, session_factory):
    repo, analysis, findings, rows = await run(db_session, session_factory, index_like_github)
    graph = analysis.stats["graph"]
    assert graph["used"] and graph["confidence"] == "current" and graph["commit"] == COMMIT
    assert graph["call_sites"] >= 3 and graph["fallback"] is None

    signature = next(f for f in by_rule(findings, "api.") if "format_name" in (f.symbol or ""))
    assert signature.kind == "confirmed_issue"
    assert "shows 1 call site(s): `handler` (app/api.py:5)" in signature.description
    removed = next(f for f in by_rule(findings, "api.") if f.symbol == "legacy_helper")
    assert "`handler` (app/api.py:5)" in removed.description

    regression = next(f for f in findings if f.category == "regression" and f.symbol == "load_users")
    assert regression.rule_id == "impact.graph-callers"
    assert "`test_load_users` (tests/test_service.py:5)" in regression.description

    calls = [r for r in rows if r.relationship_kind == "CALLS"]
    assert {(r.source_symbol, r.affected_symbol, r.affected_file_path) for r in calls} >= {
        ("format_name", "handler", "app/api.py"), ("legacy_helper", "handler", "app/api.py"),
        ("load_users", "test_load_users", "tests/test_service.py")}
    for r in calls:
        assert r.resolution == "resolved" and r.depth == 1 and r.source_line and r.graph_commit_sha == COMMIT
        assert not r.stale
    test_row = next(r for r in calls if r.affected_symbol == "test_load_users")
    assert test_row.is_test and test_row.impact_type == "test"
    assert next(r for r in calls if r.source_symbol == "format_name").impact_type == "breaking"
    assert any(r.relationship_kind == "IMPORTS" for r in rows)  # Phase 5 import rows are kept

    factors = {f["name"]: f for f in analysis.stats["risk_factors"]}
    assert factors["direct_callers"]["points"] > 0 and "graph_confidence" not in factors
    assert factors["untested_callers"]["detail"].startswith("1 confirmed caller")  # handler: no test calls it

    format_test = next(f for f in by_rule(findings, "tests.") if f.symbol == "format_name")
    assert "No test reaches it through the dependency graph either." in format_test.description


@pytest.mark.asyncio
async def test_changed_files_indexed_at_another_version_are_labelled_stale(db_session, session_factory):
    # index_repository stores sha1(text), not the git blob SHA: every indexed file looks different.
    _, analysis, findings, rows = await run(db_session, session_factory, index_repository)
    graph = analysis.stats["graph"]
    assert graph["used"] and graph["confidence"] == "stale" and "app/service.py" in graph["stale_files"]
    assert all(r.stale for r in rows if r.relationship_kind == "CALLS" and r.source_file_path == "app/service.py")
    signature = next(f for f in by_rule(findings, "api.") if "format_name" in (f.symbol or ""))
    assert "different version of this file" in signature.description
    factors = {f["name"]: f for f in analysis.stats["risk_factors"]}
    assert factors["graph_confidence"]["points"] == 3


@pytest.mark.asyncio
async def test_without_a_usable_graph_the_analysis_falls_back_to_imports(db_session, session_factory):
    async def old_graph(session, repo):
        repo.graph_status = "needs_rebuild"
        await session.commit()

    _, analysis, findings, rows = await run(db_session, session_factory, index_like_github, old_graph)
    graph = analysis.stats["graph"]
    assert not graph["used"] and graph["fallback"] == "imports" and "rebuild" in graph["reason"]
    assert "impact estimated from imports only" in analysis.stats["categories"]["regression"]["note"]
    assert rows and {r.relationship_kind for r in rows} == {"IMPORTS"}
    assert all(r.graph_commit_sha is None for r in rows)
    signature = next(f for f in by_rule(findings, "api.") if "format_name" in (f.symbol or ""))
    assert signature.kind == "confirmed_issue" and "call site" not in signature.description  # importers only
    factors = {f["name"]: f for f in analysis.stats["risk_factors"]}
    assert factors["graph_confidence"]["points"] == 5 and "direct_callers" not in factors


@pytest.mark.asyncio
async def test_report_returns_the_frozen_graph_snapshot(client, db_session, session_factory):
    user, repo, headers = await make_repo(db_session)
    await index_like_github(db_session, repo, BASE)
    pr = await make_pr(db_session, repo)
    analysis = await make_analysis(db_session, pr)
    assert (await run_pr_analysis(str(analysis.id), session_factory, FakePRGitHub(BASE, HEAD))).status == "completed"

    # The repository graph moves on (handler no longer calls format_name); the report does not.
    moved = dict(BASE)
    moved["app/api.py"] = "def handler(request):\n    return None\n"
    await index_like_github(db_session, repo, moved, commit="d" * 40)

    body = (await client.get(f"/api/v1/pr-analyses/{analysis.id}", headers=headers)).json()
    impacts = [i for i in body["impacts"] if i["relationship_kind"] == "CALLS"]
    handler = next(i for i in impacts if i["source_symbol"] == "format_name")
    assert handler["affected_symbol"] == "handler" and handler["resolution"] == "resolved"
    assert handler["graph_commit_sha"] == COMMIT and handler["source_line"] == 5 and handler["depth"] == 1


@pytest.mark.asyncio
async def test_possible_callers_are_never_confirmed(db_session):
    repo_id = await make_store_repo(db_session)
    await apply(db_session, repo_id, PY_FILES, C1)
    repo = await db_session.get(Repository, repo_id)
    repo.is_indexed, repo.last_indexed_commit = True, C1
    await db_session.commit()
    evidence = await load_graph_evidence(db_session, repo_id, {"pkg/models.py": None},
                                         [("pkg/models.py", "User.check"), ("pkg/models.py", "User.rename")])
    check = evidence.get("pkg/models.py", "User.check")
    assert [c.caller for c in check.confirmed_callers] == []
    assert [(c.caller, c.resolution) for c in check.possible_callers] == [("run", "ambiguous")]
    text = describe_call_sites(check, evidence, "pkg/models.py")
    assert "possible call site(s)" in text and "not confirmed" in text and "shows" not in text
    rename = evidence.get("pkg/models.py", "User.rename")
    assert {(c.caller, c.resolution) for c in rename.callers} == {("run", "resolved"), ("run", "inferred")}
    assert len(rename.confirmed_callers) == 1


def test_risk_counts_only_confirmed_graph_evidence():
    base = dict(changed_code_lines=0, changed_public_symbols=0, breaking_changes=0, importer_files=0, findings=[],
                code_changed_without_tests=False, skipped_files=0)
    assert assess_risk(**base).score == 0  # defaults keep the Phase 5 score
    risk = assess_risk(**base, direct_callers=4, indirect_dependents=6, untested_callers=2, graph_confidence="current")
    assert {f.name: f.points for f in risk.factors} == {"direct_callers": 8, "indirect_dependents": 3,
                                                        "untested_callers": 4}
    capped = assess_risk(**base, direct_callers=100, indirect_dependents=100, untested_callers=100)
    assert {f.name: f.points for f in capped.factors} == {"direct_callers": 15, "indirect_dependents": 10,
                                                          "untested_callers": 10}


@pytest.mark.asyncio
async def test_snapshot_rows_prefer_confirmed_calls(db_session):
    from app.pr_analysis.workflow import _graph_rows

    repo_id = await make_store_repo(db_session)
    await apply(db_session, repo_id, PY_FILES, C1)
    repo = await db_session.get(Repository, repo_id)
    repo.is_indexed, repo.last_indexed_commit = True, C1
    await db_session.commit()
    evidence = await load_graph_evidence(db_session, repo_id, {"pkg/models.py": None},
                                         [("pkg/models.py", "User.rename")])
    rows = [r for r in _graph_rows(evidence, set()) if r["affected_symbol"] == "run"]
    assert len(rows) == 1  # one row per caller
    assert (rows[0]["impact_type"], rows[0]["resolution"]) == ("direct", "resolved")


@pytest.mark.asyncio
async def test_tests_reaching_only_through_possible_paths_are_not_coverage(db_session):
    """Found validating civiclens: `store.scheme()` in a test is an inferred call, so the report must
    not say the graph *confirms* a test reaches `Store.scheme`, nor count it as coverage."""
    files = {
        "m.py": ("class Store:\n    def scheme(self):\n        return 1\n\n\n"
                 "def helper():\n    return 2\n\n\ndef api(store):\n    return store.scheme() + helper()\n"),
        "app.py": "from m import helper\n\n\ndef handler():\n    return helper()\n",
        "tests/test_m.py": ("from m import helper\n\n\ndef test_scheme(store):\n    assert store.scheme() == 1\n\n\n"
                            "def test_helper():\n    assert helper() == 2\n"),
    }
    repo_id = await make_store_repo(db_session)
    await apply(db_session, repo_id, files, C1)
    repo = await db_session.get(Repository, repo_id)
    repo.is_indexed, repo.last_indexed_commit = True, C1
    await db_session.commit()
    evidence = await load_graph_evidence(db_session, repo_id, {"m.py": None},
                                         [("m.py", "Store.scheme"), ("m.py", "helper")])
    scheme, helper = evidence.get("m.py", "Store.scheme"), evidence.get("m.py", "helper")
    assert scheme.tests and not scheme.confirmed_tests  # only an inferred path from test_scheme
    assert {t.node.label for t in scheme.possible_tests} == {"test_scheme"}
    assert {t.node.label for t in helper.confirmed_tests} == {"test_helper"}
    stats = evidence.stats()
    assert (stats["tests_reaching"], stats["possible_tests_reaching"]) == (1, 1)
    # Confirmed non-test callers: `handler` and `api` (both call helper). No test calls either of them.
    assert stats["untested_callers"] == 2
