"""Fixtures for Phase 5 PR analysis tests.

``FakePRGitHub`` serves one or more pull requests from in-memory base/head file sets:
real unified-diff patches (``difflib``), git-style blob SHAs, a merge base, the
compare / PR files / contents endpoints and a mutable PR head for "new commit
pushed" scenarios. ``ScriptedReviewer`` stands in for Gemini.
"""

import difflib
import hashlib
from typing import Any, Callable, Dict, List, Optional

from app.models import PRAnalysis, PullRequest, Repository
from app.services.github_service import GitHubNotFoundError, GitHubServiceError

BASE_SHA = "a" * 40
HEAD_SHA = "b" * 40
MERGE_BASE_SHA = "c" * 40


def blob_sha(text: str) -> str:
    data = text.encode("utf-8")
    return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()


def make_patch(old: Optional[str], new: Optional[str]) -> str:
    old_lines = (old or "").splitlines(keepends=True)
    new_lines = (new or "").splitlines(keepends=True)
    diff = list(difflib.unified_diff(old_lines, new_lines, n=3))
    body = [line if line.endswith("\n") else line + "\n" for line in diff[2:]]
    return "".join(body).rstrip("\n")


class FakePRGitHub:
    def __init__(self, base_files: Dict[str, str], head_files: Dict[str, str], *, number: int = 7,
                 base_sha: str = BASE_SHA, head_sha: str = HEAD_SHA, title: str = "Improve things",
                 body: str = "Description", renames: Optional[Dict[str, str]] = None,
                 extra_entries: Optional[List[Dict[str, Any]]] = None):
        self.base_files = dict(base_files)
        self.head_files = dict(head_files)
        self.number = number
        self.base_sha = base_sha
        self.head_sha = head_sha
        self.title = title
        self.body = body
        self.renames = renames or {}  # new path -> old path
        self.extra_entries = extra_entries or []
        self.calls: List[str] = []
        self.blobs = {blob_sha(text): text for text in self.head_files.values()}
        self.fail: Dict[str, Exception] = {}  # method name -> exception to raise once
        self.head_after_calls: Optional[Dict[str, Any]] = None  # {"after": n, "sha": ...}
        self.state = "open"
        self.pr_list: Optional[List[Dict[str, Any]]] = None

    def _maybe_fail(self, name: str) -> None:
        self.calls.append(name)
        if name in self.fail:
            raise self.fail.pop(name)

    def pr_payload(self) -> Dict[str, Any]:
        head = self.head_sha
        moved = self.head_after_calls
        if moved and self.calls.count("get_pull_request") > moved["after"]:
            head = moved["sha"]
        return {
            "number": self.number, "title": self.title, "body": self.body, "state": self.state,
            "html_url": f"https://github.com/org/repo/pull/{self.number}",
            "user": {"login": "dev", "avatar_url": "https://avatars.githubusercontent.com/u/1"},
            "base": {"ref": "main", "sha": self.base_sha},
            "head": {"ref": "feature", "sha": head, "repo": {"full_name": "org/repo"}},
            "updated_at": "2026-12-01T10:00:00Z", "draft": False, "additions": 1, "deletions": 1,
            "changed_files": len(self.entries()),
        }

    def entries(self) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        renamed_from = set(self.renames.values())
        for path in sorted(set(self.base_files) | set(self.head_files)):
            if path in renamed_from and path not in self.head_files:
                continue
            old_path = self.renames.get(path, path)
            old, new = self.base_files.get(old_path), self.head_files.get(path)
            if old == new:
                continue
            if old is None:
                status = "added"
            elif new is None:
                status = "removed"
            elif old_path != path:
                status = "renamed"
            else:
                status = "modified"
            patch = make_patch(old, new)
            entry = {"filename": path, "status": status, "additions": patch.count("\n+") + patch.startswith("+"),
                     "deletions": patch.count("\n-") + patch.startswith("-"), "patch": patch,
                     "sha": blob_sha(new) if new is not None else "0" * 40}
            if status == "renamed":
                entry["previous_filename"] = old_path
            result.append(entry)
        return result + self.extra_entries

    async def get_pull_request(self, inst, owner, repo, number):
        self._maybe_fail("get_pull_request")
        if number != self.number:
            raise GitHubServiceError("not found", 404)
        return self.pr_payload()

    async def compare_commits(self, inst, owner, repo, base, head):
        self._maybe_fail("compare_commits")
        return {"merge_base_commit": {"sha": MERGE_BASE_SHA}, "files": self.entries()}

    async def list_pull_request_files(self, inst, owner, repo, number):
        self._maybe_fail("list_pull_request_files")
        return self.entries()

    async def list_pull_requests(self, inst, owner, repo, state="open", max_pages=5):
        self._maybe_fail("list_pull_requests")
        return self.pr_list if self.pr_list is not None else [self.pr_payload()]

    async def get_blob(self, inst, owner, repo, sha):
        self._maybe_fail("get_blob")
        if sha not in self.blobs:
            raise GitHubNotFoundError("blob")
        return self.blobs[sha].encode("utf-8")

    async def get_file_bytes_at_commit(self, inst, owner, repo, path, commit):
        self._maybe_fail("get_file_bytes_at_commit")
        assert commit == MERGE_BASE_SHA, "base content must come from the merge base"
        text = self.base_files.get(path)
        return text.encode("utf-8") if text is not None else None


class ScriptedReviewer:
    """Fake Gemini: ``responses`` maps a reviewer key (bug/security/performance/impact/summary)
    to a dict, an exception, or a callable(prompt) -> dict."""

    def __init__(self, responses: Optional[Dict[str, Any]] = None):
        self.responses = responses or {}
        self.prompts: Dict[str, str] = {}
        self.systems: Dict[str, str] = {}
        self.usage = {"promptTokenCount": 0}
        self.model = "fake-gemini"

    @staticmethod
    def key(system: str) -> str:
        if "Static analysis has already found the API changes" in system:
            return "impact"
        if "You write the summary" in system:
            return "summary"
        for category in ("bug", "security", "performance"):
            if f'"category": "{category}"' in system:
                return category
        return "unknown"

    async def complete_json(self, system: str, prompt: str, schema: Dict[str, Any]) -> Dict[str, Any]:
        key = self.key(system)
        self.prompts[key] = prompt
        self.systems[key] = system
        response = self.responses.get(key, {"findings": []} if key in ("bug", "security", "performance")
                                      else {"breaking_explanations": [], "regression_explanation": ""}
                                      if key == "impact" else {"summary": "Summary from the model."})
        if isinstance(response, Exception):
            raise response
        if callable(response):
            return response(prompt)
        return response


async def make_pr(session, repo: Repository, *, number: int = 7, base_sha: str = BASE_SHA,
                  head_sha: str = HEAD_SHA, title: str = "Improve things") -> PullRequest:
    pr = PullRequest(repository_id=repo.id, pr_number=number, title=title, description="Description",
                     author_username="dev", state="open", base_branch="main", head_branch="feature",
                     base_sha=base_sha, head_sha=head_sha)
    session.add(pr)
    await session.commit()
    return pr


async def make_analysis(session, pr: PullRequest, status: str = "pending") -> PRAnalysis:
    analysis = PRAnalysis(pull_request_id=pr.id, base_sha=pr.base_sha, head_sha=pr.head_sha, status=status,
                          trigger="manual")
    session.add(analysis)
    await session.commit()
    return analysis


def reviewer_factory(reviewer: Optional[ScriptedReviewer]) -> Callable[[], Optional[ScriptedReviewer]]:
    return lambda: reviewer
