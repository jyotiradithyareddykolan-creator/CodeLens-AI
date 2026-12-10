"""Phase 7 change detection: tree diff by blob SHA, rename pairing, fallbacks."""

import pytest

from app.indexing.changes import (
    INDEX_PIPELINE_VERSION,
    CompareResult,
    StoredFile,
    TargetFile,
    compare_renames,
    detect_changes,
)
from app.indexing.discovery import DiscoveryError, discover_files
from app.services.github_service import GitHubNotFoundError, GitHubRateLimitError, GitHubServiceError

A, B = "a" * 40, "b" * 40


def s(path, blob, lang="python", **kw):
    return StoredFile(path=path, blob_sha=blob * 40 if len(blob) == 1 else blob, language=lang, **kw)


def t(path, blob, lang="python"):
    return TargetFile(path=path, blob_sha=blob * 40 if len(blob) == 1 else blob, language=lang)


def test_classifies_added_modified_deleted_unchanged():
    cs = detect_changes([s("a.py", "1"), s("b.py", "2"), s("c.py", "3")],
                        [t("a.py", "1"), t("b.py", "9"), t("d.py", "4")], base_commit=A, target_commit=B)
    assert (cs.added, cs.modified, cs.deleted, cs.unchanged) == (["d.py"], ["b.py"], ["c.py"], ["a.py"])
    assert cs.renamed == [] and cs.to_process == ["b.py", "d.py"]
    assert cs.counts() == {"added": 1, "modified": 1, "deleted": 1, "renamed": 0, "unchanged": 1, "reprocess": 0}
    assert not cs.metadata["full_reconciliation"]


def test_no_changes_is_empty():
    cs = detect_changes([s("a.py", "1")], [t("a.py", "1")], base_commit=A, target_commit=B)
    assert cs.is_empty and cs.to_process == [] and cs.unchanged == ["a.py"]


def test_pure_rename_and_directory_move_are_paired_by_blob_and_moved_without_parsing():
    cs = detect_changes([s("pkg/util.py", "1"), s("x.py", "2")],
                        [t("lib/helpers.py", "1"), t("x.py", "2")], base_commit=A, target_commit=B)
    assert cs.added == [] and cs.deleted == []
    (rename,) = cs.renamed
    assert (rename.old_path, rename.new_path, rename.source, rename.identical) == ("pkg/util.py", "lib/helpers.py",
                                                                                    "blob", True)
    assert cs.moves == [rename] and cs.to_process == []


def test_rename_with_modification_needs_github_rename_detection():
    stored, target = [s("old.py", "1")], [t("new.py", "2")]
    without = detect_changes(stored, target, base_commit=A, target_commit=B)
    assert (without.added, without.deleted, without.renamed) == (["new.py"], ["old.py"], [])
    cs = detect_changes(stored, target, base_commit=A, target_commit=B,
                        compare=CompareResult([("old.py", "new.py")], "ok"))
    (rename,) = cs.renamed
    assert rename.source == "compare" and not rename.identical
    assert cs.moves == [] and cs.to_process == ["new.py"] and cs.added == cs.deleted == []


def test_renames_across_languages_or_of_excluded_files_are_delete_plus_add():
    cs = detect_changes([s("a.js", "1", "javascript"), s("secret.py", "2", excluded=True)],
                        [t("a.ts", "1", "typescript"), t("secret2.py", "2")], base_commit=A, target_commit=B)
    assert cs.renamed == [] and cs.added == ["a.ts", "secret2.py"] and cs.deleted == ["a.js", "secret.py"]


def test_duplicate_contents_pair_deterministically():
    stored = [s("a1.py", "1"), s("a2.py", "1")]
    target = [t("b2.py", "1"), t("b1.py", "1"), t("b3.py", "1")]
    first = detect_changes(stored, target, base_commit=A, target_commit=B)
    second = detect_changes(list(reversed(stored)), list(reversed(target)), base_commit=A, target_commit=B)
    assert first.to_dict() == second.to_dict()
    assert [(r.old_path, r.new_path) for r in first.renamed] == [("a1.py", "b1.py"), ("a2.py", "b2.py")]
    assert first.added == ["b3.py"]


def test_compare_pairs_are_only_used_for_real_deletes_and_adds():
    cs = detect_changes([s("a.py", "1"), s("b.py", "2")], [t("a.py", "1"), t("c.py", "3")],
                        base_commit=A, target_commit=B,
                        compare=CompareResult([("a.py", "c.py"), ("b.py", "c.py"), ("zz.py", "c.py")], "ok"))
    assert [(r.old_path, r.new_path) for r in cs.renamed] == [("b.py", "c.py")]
    assert cs.unchanged == ["a.py"]


def test_old_pipeline_version_and_force_full_reprocess_unchanged_files():
    stored = [s("a.py", "1", index_version=INDEX_PIPELINE_VERSION - 1), s("b.py", "2"), s("c.py", "3")]
    target = [t("a.py", "1"), t("b.py", "2"), t("d.py", "3")]
    cs = detect_changes(stored, target, base_commit=A, target_commit=B)
    assert cs.reprocess == ["a.py"] and cs.unchanged == ["b.py"] and cs.to_process == ["a.py"]
    full = detect_changes(stored, target, base_commit=A, target_commit=B, force_full=True)
    assert full.reprocess == ["a.py", "b.py", "d.py"] and full.moves == []
    assert full.metadata["full_reconciliation"] and full.metadata["reason"] == "full rebuild requested"


def test_missing_base_commit_is_recorded_as_full_reconciliation():
    cs = detect_changes([s("a.py", "1")], [t("a.py", "2")], base_commit=A, target_commit=B,
                        compare=CompareResult([], "base_missing", "gone"))
    assert cs.metadata["full_reconciliation"] and "force-push" in cs.metadata["reason"]
    assert cs.modified == ["a.py"]
    first = detect_changes([], [t("a.py", "1")], base_commit=None, target_commit=B)
    assert first.added == ["a.py"] and first.metadata["reason"] == "no previous snapshot"


class CompareGitHub:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, 0

    async def compare_commits(self, inst, owner, repo, base, head):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


@pytest.mark.asyncio
async def test_compare_renames_reads_renamed_files_and_flags_divergence():
    gh = CompareGitHub({"status": "diverged", "files": [
        {"status": "renamed", "previous_filename": "a.py", "filename": "b.py"},
        {"status": "modified", "filename": "c.py"},
        {"status": "renamed", "filename": "x.py"},  # malformed: no previous name
    ]})
    result = await compare_renames(gh, 1, "o", "r", A, B)
    assert result.renames == [("a.py", "b.py")] and result.status == "ok" and "force-push" in result.detail


@pytest.mark.asyncio
async def test_compare_renames_falls_back_safely():
    assert (await compare_renames(CompareGitHub(error=GitHubNotFoundError("x")), 1, "o", "r", A, B)).status == \
        "base_missing"
    assert (await compare_renames(CompareGitHub(error=GitHubServiceError("boom", 500)), 1, "o", "r", A, B)).status \
        == "unavailable"
    big = CompareGitHub({"files": [{"status": "modified", "filename": f"f{i}"} for i in range(300)]})
    assert (await compare_renames(big, 1, "o", "r", A, B)).status == "partial"
    none = CompareGitHub({})
    assert (await compare_renames(none, 1, "o", "r", None, B)).status == "skipped" and none.calls == 0
    assert (await compare_renames(none, 1, "o", "r", B, B)).status == "same_commit" and none.calls == 0
    with pytest.raises(GitHubRateLimitError):
        await compare_renames(CompareGitHub(error=GitHubRateLimitError("slow down", 30)), 1, "o", "r", A, B)


class TreeGitHub:
    def __init__(self, responses):
        self.responses = list(responses)

    async def get_tree(self, inst, owner, repo, sha, recursive):
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.mark.asyncio
async def test_incomplete_or_failed_tree_listing_never_reads_as_an_empty_repository():
    with pytest.raises(DiscoveryError):
        await discover_files(TreeGitHub([{"sha": A, "truncated": False}]), 1, "o", "r", A)
    with pytest.raises(GitHubServiceError):
        await discover_files(TreeGitHub([GitHubServiceError("down", 502)]), 1, "o", "r", A)
    # Truncated recursive listing: walk directories; a still-truncated directory fails.
    with pytest.raises(DiscoveryError):
        await discover_files(TreeGitHub([
            {"sha": A, "tree": [], "truncated": True},
            {"sha": A, "tree": [{"path": "src", "type": "tree", "sha": "c" * 40}], "truncated": False},
            {"sha": "c" * 40, "tree": [], "truncated": True},
            {"sha": "c" * 40, "tree": [], "truncated": True},
        ]), 1, "o", "r", A)
    walked = await discover_files(TreeGitHub([
        {"sha": A, "tree": [], "truncated": True},
        {"sha": A, "tree": [{"path": "src", "type": "tree", "sha": "c" * 40}], "truncated": False},
        {"sha": "c" * 40, "tree": [{"path": "m.py", "type": "blob", "mode": "100644", "sha": "d" * 40, "size": 5}],
         "truncated": False},
    ]), 1, "o", "r", A)
    assert [f.path for f in walked.files] == ["src/m.py"] and walked.used_truncation_fallback
