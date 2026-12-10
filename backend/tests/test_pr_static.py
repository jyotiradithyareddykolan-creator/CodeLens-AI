"""Phase 5 M2: diff parsing, change collection, symbols, deterministic rules, tests, risk, validation."""

import pytest

from app.core.config import settings
from app.pr_analysis.changes import HeadMovedError, classify_file, collect_changes
from app.pr_analysis.diff import assign_hunk_ids, parse_patch, parse_unified_diff
from app.pr_analysis.risk import assess_risk
from app.pr_analysis.rules import run_rules, secret_matches
from app.pr_analysis.schemas import FindingDraft, FindingLocation, ReviewerFinding
from app.pr_analysis.symbols import changed_symbols, compare_signatures, extract_symbols
from app.pr_analysis.tests_map import TestIndex, conventional_test_names, is_test_path, missing_tests
from app.pr_analysis.validation import apply_limits, deduplicate, quote_matches, validate_reviewer_findings
from tests.pr_helpers import HEAD_SHA, MERGE_BASE_SHA, FakePRGitHub, blob_sha, make_patch


# ------------------------------------------------------------------ diff parser

def test_parse_patch_line_numbers_and_markers():
    patch = ("@@ -1,4 +1,5 @@ def f():\r\n"
             " a\r\n-b\r\n+B\r\n+C\r\n c\r\n d\r\n"
             "\\ No newline at end of file\n"
             "@@ -10 +11,2 @@\n x\n+y")
    hunks, truncated = parse_patch(patch)
    assert not truncated and len(hunks) == 2
    first = hunks[0]
    assert first.section == "def f():"
    assert [(l.kind, l.old_line, l.new_line, l.text) for l in first.lines] == [
        ("ctx", 1, 1, "a"), ("del", 2, None, "b"), ("add", None, 2, "B"), ("add", None, 3, "C"),
        ("ctx", 3, 4, "c"), ("ctx", 4, 5, "d")]
    assert first.added_lines == {2, 3} and first.removed_lines == {2}
    assert hunks[1].old_count == 1 and hunks[1].added_lines == {12}
    assert first.covers("head", 2, 3) and not first.covers("head", 4, 9)
    assert first.text_at("base", 2) == "b"


def test_parse_patch_truncates_and_handles_empty_context_lines():
    patch = "@@ -1,3 +1,3 @@\n a\n\n-b\n+c\n"
    hunks, truncated = parse_patch(patch, max_lines=2)
    assert truncated and len(hunks[0].lines) == 2
    assert hunks[0].lines[1].kind == "ctx" and hunks[0].lines[1].text == ""
    assert parse_patch(None) == ([], False)


def test_parse_unified_diff_files_renames_binary_and_deleted():
    text = """diff --git a/old.py b/new.py
similarity index 90%
rename from old.py
rename to new.py
--- a/old.py
+++ b/new.py
@@ -1 +1 @@
-x = 1
+x = 2
diff --git a/img.png b/img.png
Binary files a/img.png and b/img.png differ
diff --git a/gone.py b/gone.py
deleted file mode 100644
--- a/gone.py
+++ /dev/null
@@ -1,2 +0,0 @@
-def gone():
-    pass
diff --git a/added.ts b/added.ts
new file mode 100644
--- /dev/null
+++ b/added.ts
@@ -0,0 +1 @@
+export const a = 1;
"""
    files = parse_unified_diff(text)
    assert [(f.path, f.status, f.previous_path, f.is_binary) for f in files] == [
        ("new.py", "renamed", "old.py", False), ("img.png", "modified", None, True),
        ("gone.py", "removed", None, False), ("added.ts", "added", None, False)]
    assert files[2].deletions == 2 and files[3].additions == 1
    index = assign_hunk_ids([f.hunks for f in files])
    assert list(index) == ["H1", "H2", "H3"]


# ------------------------------------------------------------------ file classification and collection

def test_classify_file_skip_reasons(monkeypatch):
    assert classify_file({"filename": "web/app.min.js", "patch": "@@ -1 +1 @@\n-a\n+b"}, 0).skip_reason \
        == "excluded_pattern"
    assert classify_file({"filename": "node_modules/x/index.js", "patch": "@@ -1 +1 @@\n+a"}, 0).skip_reason \
        == "excluded_directory"
    docs = classify_file({"filename": "README.md", "patch": "@@ -1 +1 @@\n+a"}, 0)
    assert docs.skip_reason == "unsupported_language" and docs.hunks  # still shown in the diff viewer
    secret = classify_file({"filename": "config/.env", "patch": "@@ -0,0 +1 @@\n+KEY=1"}, 0)
    assert secret.skip_reason == "sensitive_filename" and not secret.hunks and secret.redact_all
    binary = classify_file({"filename": "a.py", "status": "modified"}, 0)
    assert binary.skip_reason == "no_patch" and not binary.analyzed
    moved = classify_file({"filename": "b.py", "status": "renamed", "previous_filename": "a.py"}, 0)
    assert moved.skip_reason == "renamed_only"
    monkeypatch.setattr(settings, "PR_ANALYSIS_MAX_FILES", 1)
    limited = classify_file({"filename": "c.py", "patch": "@@ -1 +1 @@\n+a"}, 1)
    assert limited.skip_reason == "file_limit" and not limited.hunks
    monkeypatch.setattr(settings, "PR_ANALYSIS_MAX_PATCH_LINES", 1)
    long = classify_file({"filename": "d.py", "patch": "@@ -1,2 +1,2 @@\n-a\n-b\n+c\n+d"}, 0)
    assert long.analyzed and long.patch_truncated and long.skip_reason == "patch_truncated"


@pytest.mark.asyncio
async def test_collect_changes_pins_contents_to_commits():
    base = {"a.py": "def f():\n    return 1\n", "gone.py": "X = 1\n", "old_name.py": "def g():\n    pass\n"}
    head = {"a.py": "def f():\n    return 2\n", "new.py": "def n():\n    pass\n",
            "new_name.py": "def g():\n    pass\n\n\ndef h():\n    pass\n", "gen.py": "# @generated by tool\nx = 1\n"}
    github = FakePRGitHub(base, head, renames={"new_name.py": "old_name.py"})
    changes = await collect_changes(github, 1, "o", "r", 7, "a" * 40, HEAD_SHA)
    assert changes.merge_base_sha == MERGE_BASE_SHA and changes.listing_source == "compare"
    by_path = {f.path: f for f in changes.files}
    assert by_path["a.py"].head_text == head["a.py"] and by_path["a.py"].base_text == base["a.py"]
    assert by_path["new.py"].base_text is None and by_path["new.py"].status == "added"
    assert by_path["gone.py"].status == "removed" and by_path["gone.py"].base_text == base["gone.py"]
    assert by_path["gone.py"].head_text is None
    renamed = by_path["new_name.py"]
    assert renamed.status == "renamed" and renamed.previous_path == "old_name.py"
    assert renamed.base_text == base["old_name.py"]  # base content read from the previous path
    assert not by_path["gen.py"].analyzed and by_path["gen.py"].skip_reason == "binary_or_generated"
    assert [h.hunk_id for f in changes.files for h in f.hunks] == [f"H{i}" for i in range(1, 1 + sum(
        len(f.hunks) for f in changes.files))]


@pytest.mark.asyncio
async def test_large_pr_uses_paginated_listing_and_detects_moved_head():
    extra = [{"filename": f"f{i}.txt", "status": "added", "patch": "@@ -0,0 +1 @@\n+x", "sha": blob_sha("x")}
             for i in range(300)]
    github = FakePRGitHub({}, {"a.py": "x = 1\n"}, extra_entries=extra)
    changes = await collect_changes(github, 1, "o", "r", 7, "a" * 40, HEAD_SHA)
    assert changes.listing_source == "pull_request_files" and changes.total_files == 301
    github.head_after_calls = {"after": 0, "sha": "d" * 40}
    with pytest.raises(HeadMovedError):
        await collect_changes(github, 1, "o", "r", 7, "a" * 40, HEAD_SHA)


# ------------------------------------------------------------------ symbols

def test_changed_symbols_added_modified_removed_and_module():
    base = "import os\n\ndef keep():\n    return 1\n\ndef old():\n    return 2\n"
    head = "import os\nimport sys\n\ndef keep():\n    return 3\n\ndef new():\n    return 4\n"
    b, h = extract_symbols("m.py", "python", base), extract_symbols("m.py", "python", head)
    patch = make_patch(base, head)
    hunks, _ = parse_patch(patch)
    added = {n for x in hunks for n in x.added_lines}
    removed = {n for x in hunks for n in x.removed_lines}
    result = {(c.qualified_name, c.change, c.side) for c in changed_symbols(h, b, added, removed)}
    assert ("keep", "modified", "head") in result
    assert ("new", "added", "head") in result
    assert ("old", "removed", "base") in result
    assert ("<module>", "modified", "head") in result


def test_module_lines_of_an_added_or_removed_file_are_not_called_modified():
    text = "import subprocess\n\ndef archive(name):\n    return name\n"
    symbols = extract_symbols("new.py", "python", text)
    added = changed_symbols(symbols, None, range(1, 5), [])
    assert ("<module>", "added") in {(c.qualified_name, c.change) for c in added}
    assert ("archive", "added") in {(c.qualified_name, c.change) for c in added}
    removed = changed_symbols(None, symbols, [], range(1, 5))
    assert ("<module>", "removed") in {(c.qualified_name, c.change) for c in removed}


def test_signature_comparison_python_and_typescript():
    b = extract_symbols("a.py", "python", "def f(a, b, *, flag=False):\n    pass\n\ndef _private(x):\n    pass\n")
    h = extract_symbols("a.py", "python", "def f(a, c):\n    pass\n")
    kinds = {(c.qualified_name, c.kind) for c in compare_signatures(b, h)}
    assert kinds == {("f", "removed_param"), ("f", "new_required_param")}  # private symbols ignored
    tb = extract_symbols("a.ts", "typescript", "export function g(a: string, b?: number) {}\nfunction local() {}\n")
    th = extract_symbols("a.ts", "typescript", "export function g(a: string, b?: number, c = 1) {}\n")
    assert compare_signatures(tb, th) == []  # optional additions and non-exported removals are compatible
    kw = extract_symbols("a.py", "python", "def f(a, **kwargs):\n    pass\n")
    assert [c.kind for c in compare_signatures(extract_symbols("a.py", "python", "def f(a, *, k=1):\n    pass\n"), kw)] == []


# ------------------------------------------------------------------ rules

def _rules(language, path, text, added=None):
    parsed = extract_symbols(path, language, text)
    lines = added or set(range(1, text.count("\n") + 2))
    return {m.rule_id: m for m in run_rules(language, parsed.tree, parsed.source, lines)}


def test_rules_only_fire_on_added_lines():
    text = "import os\nos.system(f'rm {x}')\nos.system(f'rm {y}')\n"
    found = run_rules("python", extract_symbols("a.py", "python", text).tree, text.encode(), {3})
    assert [m.start_line for m in found] == [3]


def test_rules_negative_cases_stay_quiet():
    text = ("import subprocess\n"
            "subprocess.run(['ls', path])\n"
            "subprocess.run('ls', shell=True)\n"
            "cursor.execute('SELECT * FROM t WHERE id = %s', (uid,))\n"
            "eval('1 + 1')\n"
            "for i in range(len(items)):\n    print(items[i])\n"
            "if x is None:\n    pass\n"
            "def f(items=None):\n    pass\n")
    assert _rules("python", "a.py", text) == {}
    js = "const a = arr[arr.length - 1];\nfor (let i = 0; i < arr.length; i++) {}\nel.textContent = html;\n"
    assert _rules("javascript", "a.js", js) == {}


def test_secret_matches_and_confirmed_vs_potential():
    text = 'A = "AKIA' + "Q" * 16 + '"\npassword = "hunter2-very-long-and-random-Zx9!"\n'
    found = {m.rule_id: m for m in secret_matches(text, {1, 2})}
    assert found["secret.aws_access_key_id"].kind == "confirmed_issue"
    assert all("AKIA" not in m.explanation for m in found.values())


# ------------------------------------------------------------------ tests mapping and risk

def test_is_test_path_and_conventions():
    for path in ("tests/test_a.py", "a_test.py", "src/conftest.py", "web/a.test.tsx", "web/__tests__/x.js",
                 "spec/a.rb"):
        assert is_test_path(path), path
    for path in ("app/testing_utils_impl.py", "src/contest.py", "app/latest.py"):
        assert not is_test_path(path), path
    assert "test_svc.py" in conventional_test_names("app/svc.py")
    assert "Button.test.tsx" in conventional_test_names("web/Button.tsx")


def test_missing_tests_uses_real_test_files():
    index = TestIndex(available=True, files={"tests/test_svc.py": "from app.svc import used\n\ndef test_used():\n    used()\n",
                                             "tests/test_new.py": "def test_covered():\n    covered()\n"})
    changed = [("app/svc.py", {"name": n, "kind": "function", "change": c, "is_public": True, "start_line": 1,
                               "end_line": 2, "side": "head"})
               for n, c in (("used", "modified"), ("covered", "modified"), ("orphan", "added"), ("_hidden", "added"))]
    changed[3][1]["is_public"] = False
    results = {r.symbol: r for r in missing_tests(changed, index, ["tests/test_new.py"])}
    assert set(results) == {"used", "orphan"}  # covered by a test changed in the PR; private ignored
    assert results["used"].existing_references == [("tests/test_svc.py", 1)]
    assert results["orphan"].existing_references == []


def test_new_symbol_is_not_covered_by_an_unrelated_word_match():
    # Seen on a real PR: `archive` was added to codelens_demo.py and an unrelated test
    # used the word "archive", so the report claimed existing tests referenced it.
    index = TestIndex(available=True, files={
        "tests/test_discovery.py": "def test_listing():\n    assert page.archive is None\n",
        "tests/test_demo.py": "from app.demo import helper, archive\n\ndef test_helper():\n    helper()\n",
    })
    changed = [("app/codelens_demo.py", {"name": "archive", "kind": "function", "change": "added",
                                         "is_public": True, "start_line": 4, "end_line": 6, "side": "head"}),
               ("app/demo.py", {"name": "archive", "kind": "function", "change": "added",
                                "is_public": True, "start_line": 1, "end_line": 2, "side": "head"}),
               ("app/codelens_demo.py", {"name": "archive", "kind": "function", "change": "modified",
                                         "is_public": True, "start_line": 4, "end_line": 6, "side": "head"})]
    unrelated, same_module, modified = missing_tests(changed, index, [])
    assert unrelated.existing_references == []  # reported as "No test references `archive`"
    assert same_module.existing_references == [("tests/test_demo.py", 1)]  # test imports the changed module
    # an existing symbol keeps every word match, as before
    assert modified.existing_references == [("tests/test_demo.py", 1), ("tests/test_discovery.py", 2)]


def test_risk_score_is_transparent():
    finding = FindingDraft(category="security", severity="high", kind="confirmed_issue", title="Shell injection",
                           explanation="x", location=FindingLocation(file_path="a.py", start_line=1, end_line=1))
    risk = assess_risk(changed_code_lines=400, changed_public_symbols=3, breaking_changes=1, importer_files=4,
                       findings=[finding], code_changed_without_tests=True, skipped_files=0)
    points = {f.name: f.points for f in risk.factors}
    assert points == {"size": 20, "public_api": 9, "breaking_changes": 15, "dependents": 4,
                      "serious_findings": 10, "no_test_changes": 10}
    assert risk.score == 68 and risk.level == "high"
    low = assess_risk(changed_code_lines=10, changed_public_symbols=0, breaking_changes=0, importer_files=0,
                      findings=[], code_changed_without_tests=False, skipped_files=0)
    assert low.level == "low" and low.score == 0


# ------------------------------------------------------------------ validation and dedup

def _draft(**kw):
    base = dict(category="bug", severity="medium", kind="potential_risk", title="Problem here", explanation="x",
                location=FindingLocation(file_path="a.py", start_line=5, end_line=6), source="static_rule",
                rule_id="py.x", confidence_label="high")
    base.update(kw)
    return FindingDraft(**base)


def test_deduplicate_merges_rule_and_ai_findings():
    rule = _draft()
    ai = _draft(source="llm", rule_id=None, kind="confirmed_issue", severity="high", confidence_label="medium",
                explanation="AI says so", location=FindingLocation(file_path="a.py", start_line=6, end_line=6))
    other = _draft(category="performance", rule_id="py.y")
    merged = deduplicate([ai, rule, other, rule.model_copy()])
    assert len(merged) == 2
    bug = next(f for f in merged if f.category == "bug")
    assert bug.source == "static_rule+llm" and bug.confidence_label == "high" and bug.severity == "high"
    assert "AI reviewer: AI says so" in bug.explanation


def test_ai_bug_describing_the_same_injection_folds_into_the_security_finding():
    # Seen on a real PR: the bug reviewer also reported the shell injection that the
    # security rule and reviewer had already reported, so the report showed it twice.
    loc = FindingLocation(file_path="demo.py", start_line=5, end_line=5)
    security = _draft(category="security", severity="high", kind="confirmed_issue", rule_id="py.subprocess-shell-true",
                      title="`shell=True` with a dynamically built command", location=loc)
    misfiled = _draft(category="bug", source="llm", rule_id=None, severity="high", confidence_label="medium",
                      title="Command Injection Risk in archive function via shell=True",
                      explanation="Formatting the untrusted name into the command allows arbitrary command execution.",
                      location=FindingLocation(file_path="demo.py", start_line=4, end_line=6))
    real_bug = _draft(category="bug", source="llm", rule_id=None, title="Return value ignored",
                      explanation="The exit status of the tar process is never checked.",
                      location=FindingLocation(file_path="demo.py", start_line=5, end_line=5))
    for order in ([security, misfiled, real_bug], [misfiled, real_bug, security]):
        merged = deduplicate(order)
        assert sorted(f.category for f in merged) == ["bug", "security"]
        sec = next(f for f in merged if f.category == "security")
        assert sec.kind == "confirmed_issue" and sec.rule_id == "py.subprocess-shell-true"
        assert next(f for f in merged if f.category == "bug").title == "Return value ignored"


def test_apply_limits(monkeypatch):
    monkeypatch.setattr(settings, "PR_ANALYSIS_MAX_FINDINGS_PER_FILE", 2)
    monkeypatch.setattr(settings, "PR_ANALYSIS_MAX_FINDINGS", 3)
    drafts = [_draft(rule_id=f"r{i}", location=FindingLocation(file_path=f"{i % 2}.py", start_line=i + 1,
                                                                end_line=i + 1)) for i in range(6)]
    kept, dropped = apply_limits(drafts)
    assert len(kept) == 3 and dropped == 3


@pytest.mark.asyncio
async def test_validation_rules():
    base = {"a.py": "def f(x):\n    return x\n"}
    head = {"a.py": "def f(x):\n    if x == None:\n        return 0\n    return x\n"}
    changes = await collect_changes(FakePRGitHub(base, head), 1, "o", "r", 7, "a" * 40, HEAD_SHA)
    file = changes.files[0]
    assert quote_matches(file, "head", 2, 2, "if x == None:")
    assert not quote_matches(file, "head", 2, 2, "if y is None")

    def item(**kw):
        data = dict(category="bug", severity="low", kind="confirmed_issue", title="None comparison",
                    explanation="Use is None", file_path="a.py", side="head", start_line=2, end_line=2,
                    evidence_ids=["H1"], quoted_code="if x == None:")
        data.update(kw)
        return ReviewerFinding(**data)

    result = validate_reviewer_findings([
        item(),
        item(start_line=1, end_line=1, quoted_code="def f(x):"),  # unchanged line
        item(start_line=40, end_line=41, evidence_ids=["[H1]"]),  # outside hunk -> snapped (small hunk)
        item(side="base", start_line=2, end_line=2),  # base line 2 is context, not removed
        item(evidence_ids=["S3"]),  # no diff evidence / unknown source
        item(file_path="b.py"),
        item(title="<script>", explanation="see [x](javascript:alert(1))"),
    ], changes, {"bug"}, "bug")
    reasons = [r.reason for r in result.rejected]
    assert reasons == ["not_changed_code", "not_changed_code", "unknown_evidence_id", "file_not_in_diff"]
    assert len(result.accepted) == 3
    snapped = result.accepted[1]
    assert (snapped.location.start_line, snapped.location.end_line) == (2, 3)
    # The quote verifies against the real lines it was snapped to, so it stays confirmed.
    assert snapped.kind == "confirmed_issue" and snapped.confidence_label == "medium"
    assert "javascript:" not in result.accepted[2].explanation
    assert result.accepted[0].kind == "confirmed_issue" and result.accepted[0].confidence_label == "medium"
