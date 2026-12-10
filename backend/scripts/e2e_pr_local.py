"""Local end-to-end check of Phase 5 PR analysis and the Phase 6 dependency graph on the real stack.

Runs the real FastAPI app, a real Celery worker process, real Redis and real
PostgreSQL + pgvector. GitHub and Gemini are replaced by a local HTTP server that
implements the REST endpoints CodeLens calls (installation tokens, commits, trees,
blobs, pulls, compare, contents, generateContent). Nothing is sent to GitHub or Google.

    cd backend
    venv\\Scripts\\python scripts\\e2e_pr_local.py

Requirements: `docker compose up -d db redis`, and a DISPOSABLE database (default
`codelens_test`; it is wiped).

Scenario: index the base commit -> sync PRs -> signed `opened` webhook -> worker
analyses the PR (static rules + scripted Gemini reviewers, one fabricated finding) ->
re-delivery is ignored -> `synchronize` webhook supersedes the old analysis and the
new head is analysed -> forced manual re-run -> history. Phase 6: the graph is built
while indexing (status, overview, search, callers, impact), the PR report carries graph
call sites, and a graph rebuild runs as a Celery indexing job.
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))

# e2e_local has no app imports at module level, so importing it does not load settings.
from e2e_local import (  # noqa: E402
    WEBHOOK_SECRET, assert_disposable_database, configure_environment, git_sha, write_private_key,
)

# Fixtures come from the test modules, which import app settings. They are loaded in
# main() only AFTER the e2e environment (disposable DATABASE_URL) is in place.
BASE: dict = {}
HEAD: dict = {}
HEAD2: dict = {}
make_patch = None


def load_fixtures() -> None:
    global BASE, HEAD, HEAD2, make_patch
    from tests.pr_helpers import make_patch as _make_patch
    from tests.test_pr_workflow import BASE as _BASE, HEAD as _HEAD

    BASE, HEAD, make_patch = _BASE, _HEAD, _make_patch
    HEAD2 = dict(HEAD)
    HEAD2["app/service.py"] = HEAD["app/service.py"].replace("range(len(ids) + 1)", "range(len(ids))")


def commit_sha(files: dict) -> str:
    return hashlib.sha1(json.dumps(sorted((p, git_sha(c.encode())) for p, c in files.items())).encode()).hexdigest()


class Remote:
    def __init__(self):
        self.commits = {}
        self.blobs = {}
        self.base_sha = self.add(BASE)
        self.head_sha = self.add(HEAD)
        self.state = "open"
        self.updated = "2026-12-01T10:00:00Z"
        self.calls = {"tokens": 0, "compare": 0, "contents": 0, "blobs": 0, "pulls": 0, "gemini": 0}
        self.lock = threading.Lock()

    def add(self, files: dict) -> str:
        sha = commit_sha(files)
        self.commits[sha] = files
        for text in files.values():
            self.blobs[git_sha(text.encode())] = text.encode()
        return sha

    def pr(self) -> dict:
        return {"number": 7, "title": "Add archive helper", "body": "Adds archive().", "state": self.state,
                "draft": False, "merged": False, "updated_at": self.updated,
                "html_url": "https://github.com/e2e-org/svc/pull/7", "user": {"login": "dev"},
                "base": {"ref": "main", "sha": self.base_sha},
                "head": {"ref": "feature", "sha": self.head_sha, "repo": {"full_name": "e2e-org/svc"}},
                "additions": 10, "deletions": 4, "changed_files": 1}

    def compare(self, base: str, head: str) -> dict:
        old, new = self.commits[base], self.commits[head]
        files = []
        for path in sorted(set(old) | set(new)):
            if old.get(path) == new.get(path):
                continue
            status = "added" if path not in old else "removed" if path not in new else "modified"
            patch = make_patch(old.get(path), new.get(path))
            files.append({"filename": path, "status": status, "patch": patch,
                          "additions": patch.count("\n+") + patch.startswith("+"),
                          "deletions": patch.count("\n-") + patch.startswith("-"),
                          "sha": git_sha(new[path].encode()) if path in new else "0" * 40})
        return {"merge_base_commit": {"sha": base}, "files": files, "status": "ahead"}


def gemini_reply(system: str, prompt: str) -> dict:
    if "You write the summary" in system:
        return {"summary": "The PR adds `archive()`, which runs a shell command built from input."}
    if "Static analysis has already found" in system:
        return {"breaking_explanations": [{"finding_ref": "B1", "explanation": "Callers of the removed helper break."}],
                "regression_explanation": "Re-test the request handler."}
    if '"category": "bug"' in system:
        hunk = re.search(r'<hunk id="(H\d+)" path="app/service.py"', prompt)
        line = next((m.group(1) for m in re.finditer(r"\+ h(\d+) \| +for i in range\(len\(ids\) \+ 1\)", prompt)), None)
        findings = [{  # fabricated: file not in the diff
            "category": "bug", "severity": "critical", "kind": "confirmed_issue", "title": "Invented problem",
            "explanation": "x", "file_path": "app/secret_admin.py", "side": "head", "start_line": 1, "end_line": 1,
            "evidence_ids": ["H1"], "quoted_code": "x"}]
        if hunk and line:
            findings.append({
                "category": "bug", "severity": "high", "kind": "confirmed_issue", "title": "Loop reads past the end",
                "explanation": "range(len(ids) + 1) makes ids[i] raise IndexError on the last iteration.",
                "file_path": "app/service.py", "side": "head", "start_line": int(line), "end_line": int(line),
                "evidence_ids": [hunk.group(1)], "quoted_code": "for i in range(len(ids) + 1):"})
        return {"findings": findings}
    return {"findings": []}


def make_handler(holder: dict):
    class Handler(BaseHTTPRequestHandler):
        @property
        def remote(self) -> "Remote":
            return holder["remote"]

        def log_message(self, *args):
            pass

        def _send(self, status, body, content_type="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            remote = self.remote
            path = urlparse(self.path).path
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if path.startswith("/app/installations/") and path.endswith("/access_tokens"):
                remote.calls["tokens"] += 1
                expires = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
                return self._send(201, {"token": "ghs_e2e_installation_token", "expires_at": expires})
            if path.endswith(":batchEmbedContents"):
                requests = json.loads(body)["requests"]
                embeddings = []
                for r in requests:
                    seed = hashlib.sha256(r["content"]["parts"][0]["text"].encode()).digest()
                    embeddings.append({"values": [((seed[i % 32] + i) % 97) / 97.0 + 0.01 for i in range(768)]})
                return self._send(200, {"embeddings": embeddings, "usageMetadata": {"promptTokenCount": 10}})
            if path.endswith(":generateContent"):
                assert self.headers.get("x-goog-api-key") == "e2e-fake-gemini-key"
                with remote.lock:
                    remote.calls["gemini"] += 1
                request = json.loads(body)
                system = request["systemInstruction"]["parts"][0]["text"]
                prompt = request["contents"][-1]["parts"][0]["text"]
                text = json.dumps(gemini_reply(system, prompt))
                return self._send(200, {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}],
                                        "usageMetadata": {"promptTokenCount": len(prompt) // 4, "candidatesTokenCount": 50},
                                        "modelVersion": "e2e-fake-gemini"})
            return self._send(404, {"message": "Not Found"})

        def do_GET(self):
            remote = self.remote
            parsed = urlparse(self.path)
            parts = [unquote(p) for p in parsed.path.strip("/").split("/")]
            query = parse_qs(parsed.query)
            assert self.headers.get("Authorization") == "Bearer ghs_e2e_installation_token"
            if len(parts) == 3 and parts[0] == "repos":
                return self._send(200, {"default_branch": "main", "private": True})
            if len(parts) >= 5 and parts[3] == "commits":
                return self._send(200, remote.base_sha.encode(), "text/plain")
            if len(parts) == 6 and parts[3:5] == ["git", "trees"]:
                files = remote.commits[parts[5]]
                tree = [{"path": p, "mode": "100644", "type": "blob", "sha": git_sha(c.encode()), "size": len(c)}
                        for p, c in files.items()]
                return self._send(200, {"sha": parts[5], "tree": tree, "truncated": False})
            if len(parts) == 6 and parts[3:5] == ["git", "blobs"]:
                remote.calls["blobs"] += 1
                return self._send(200, remote.blobs[parts[5]], "application/octet-stream")
            if len(parts) == 4 and parts[3] == "pulls":
                remote.calls["pulls"] += 1
                return self._send(200, [remote.pr()])
            if len(parts) == 5 and parts[3] == "pulls":
                remote.calls["pulls"] += 1
                return self._send(200, remote.pr()) if parts[4] == "7" else self._send(404, {"message": "Not Found"})
            if len(parts) == 5 and parts[3] == "compare":
                remote.calls["compare"] += 1
                base, head = parts[4].split("...")
                assert query.get("per_page") == ["1"]
                return self._send(200, remote.compare(base, head))
            if len(parts) >= 5 and parts[3] == "contents":
                remote.calls["contents"] += 1
                files = remote.commits.get(query.get("ref", [""])[0], {})
                path = "/".join(parts[4:])
                if path not in files:
                    return self._send(404, {"message": "Not Found"})
                return self._send(200, files[path].encode(), "application/octet-stream")
            return self._send(404, {"message": "Not Found"})

    return Handler


def signed(payload: dict, event: str, delivery: str):
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return body, {"X-GitHub-Event": event, "X-GitHub-Delivery": delivery, "X-Hub-Signature-256": signature,
                  "Content-Type": "application/json"}


async def wait_for_analysis(client, headers, pr_id, timeout=180):
    deadline = time.time() + timeout
    while time.time() < deadline:
        detail = (await client.get(f"/api/v1/pull-requests/{pr_id}", headers=headers)).json()
        active = detail["active_analysis"]
        if not active:
            return detail
        print(f"    ... {active['status']:<8} {active.get('phase') or '':<18} {active['progress']:3d}%", flush=True)
        await asyncio.sleep(1.5)
    raise TimeoutError("analysis did not finish in time")


async def scenario(remote: Remote) -> dict:
    import httpx

    from app.core.security import create_access_token
    from app.database.session import AsyncSessionLocal
    from app.main import app
    from app.models import GitHubInstallation, Repository, User

    async with AsyncSessionLocal() as s:
        user = User(github_id=515151, username="e2e-pr-user")
        s.add(user)
        await s.flush()
        inst = GitHubInstallation(user_id=user.id, installation_id=987654, account_login="e2e-org")
        s.add(inst)
        await s.flush()
        repo = Repository(installation_id=inst.id, github_repo_id=333444, name="svc", owner="e2e-org",
                          full_name="e2e-org/svc", default_branch="main")
        s.add(repo)
        await s.commit()
        repo_id, user_id = repo.id, user.id
    headers = {"Authorization": f"Bearer {create_access_token(str(user_id))}"}
    report = {}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://e2e", timeout=60) as client:
        print("[1] index the base commit")
        assert (await client.post(f"/api/v1/repositories/{repo_id}/index", headers=headers)).status_code == 202
        deadline = time.time() + 120
        while (await client.get(f"/api/v1/repositories/{repo_id}/index/status", headers=headers)).json()["active_job"]:
            assert time.time() < deadline
            await asyncio.sleep(1)
        index = (await client.get(f"/api/v1/repositories/{repo_id}/index/status", headers=headers)).json()
        assert index["latest_job"]["status"] == "succeeded", index["latest_job"]

        print("[1b] dependency graph built with the index")
        graph_url = f"/api/v1/repositories/{repo_id}/graph"
        gstatus = (await client.get(f"{graph_url}/status", headers=headers)).json()
        assert gstatus["status"] == "ready" and gstatus["graph_commit_sha"] == index["last_indexed_commit"], gstatus
        overview = (await client.get(f"{graph_url}/overview", headers=headers)).json()
        assert {"module:app", "module:tests"} <= {n["key"] for n in overview["nodes"]}, overview
        found = (await client.get(f"{graph_url}/search", params={"q": "format_name"}, headers=headers)).json()
        assert found["items"][0]["key"] == "app/service.py::format_name", found
        callers = (await client.get(f"{graph_url}/callers", params={"path": "app/service.py",
                                                                   "qualified_name": "format_name"},
                                    headers=headers)).json()
        assert [(c["node"]["key"], c["resolution"], c["line"]) for c in callers["items"]] == [
            ("app/api.py::handler", "resolved", 5)], callers
        impact = (await client.post(f"{graph_url}/impact", json={"targets": [
            {"file_path": "app/service.py", "qualified_name": "load_users"}]}, headers=headers)).json()
        assert {"app/api.py::handler"} <= {i["node"]["key"] for i in impact["items"]}, impact
        assert [t["node"]["key"] for t in impact["tests"]] == ["tests/test_service.py::test_load_users"], impact
        report["graph"] = {"status": gstatus["status"], "stats": {k: gstatus["stats"][k] for k in
                                                                  ("files", "symbols", "edges", "mode")},
                           "impact_counts": impact["counts"]}

        print("[2] sync pull requests (read-only)")
        sync = (await client.post(f"/api/v1/repositories/{repo_id}/pull-requests/sync", headers=headers)).json()
        assert sync["created"] == 1, sync
        listing = (await client.get(f"/api/v1/repositories/{repo_id}/pull-requests", headers=headers)).json()
        pr_id = listing["items"][0]["id"]
        report["sync"] = sync

        print("[3] signed pull_request.opened webhook -> Celery analysis")
        base_payload = {"action": "opened", "number": 7, "pull_request": remote.pr(),
                        "repository": {"id": 333444, "full_name": "e2e-org/svc"}, "installation": {"id": 987654}}
        body, hook_headers = signed(base_payload, "pull_request", "e2e-delivery-1")
        hook = await client.post("/api/v1/webhooks/github", content=body, headers=hook_headers)
        assert hook.status_code == 200 and hook.json()["status"] == "processed", hook.text
        unsigned = await client.post("/api/v1/webhooks/github", content=body, headers={
            **hook_headers, "X-GitHub-Delivery": "e2e-unsigned", "X-Hub-Signature-256": "sha256=" + "0" * 64})
        assert unsigned.status_code == 401, unsigned.text
        detail = await wait_for_analysis(client, headers, pr_id)
        first = detail["latest_analysis"]
        assert first["status"] == "completed" and first["is_current"], first
        analysis = (await client.get(f"/api/v1/pr-analyses/{first['id']}", headers=headers)).json()
        findings = (await client.get(f"/api/v1/pr-analyses/{first['id']}/findings", headers=headers)).json()
        rules = {f["rule_id"] for f in findings}
        assert {"py.subprocess-shell-true", "api.removed_symbol"} <= rules, rules
        assert not any(f["file_path"] == "app/secret_admin.py" for f in findings)  # fabricated finding rejected
        loop = [f for f in findings if f["category"] == "bug" and "range" in (f["snippet"] or "")]
        assert loop and loop[0]["source"] == "static_rule+llm", loop
        stats = analysis["stats"]
        assert stats["rejected_ai_findings_total"] >= 1 and analysis["summary_source"] == "llm"
        assert stats["index"]["indexed"] and stats["tests"]["status"] != "not_checked", stats["tests"]
        removed = next(f for f in findings if f["rule_id"] == "api.removed_symbol")
        assert removed["kind"] == "confirmed_issue" and "app/api.py" in removed["description"], removed
        assert any(f["category"] == "missing_test" for f in findings)
        assert analysis["impacts"], "no affected importers"
        graph_stats = stats["graph"]
        assert graph_stats["used"] and graph_stats["confidence"] == "current", graph_stats
        assert "`handler` (app/api.py:5)" in removed["description"], removed
        call_rows = [i for i in analysis["impacts"] if i["relationship_kind"] == "CALLS"]
        assert any(i["affected_symbol"] == "handler" and i["resolution"] == "resolved" and i["source_line"] == 5
                   and i["graph_commit_sha"] == index["last_indexed_commit"] for i in call_rows), call_rows
        assert any(f["name"] == "direct_callers" for f in stats["risk_factors"]), stats["risk_factors"]
        report["first_analysis"] = {
            "status": first["status"], "risk": (first["risk_level"], first["risk_score"]),
            "findings": sorted((f["category"], f["kind"], f["rule_id"] or f["source"]) for f in findings),
            "rejected_ai_findings": stats["rejected_ai_findings_total"],
            "categories": {k: v["status"] for k, v in stats["categories"].items()},
            "summary": analysis["summary"], "duration_seconds": stats["duration_seconds"],
            "graph": graph_stats, "impact_rows": len(analysis["impacts"]),
        }

        print("[4] re-delivery and new delivery id for the same commit")
        again = await client.post("/api/v1/webhooks/github", content=body, headers=hook_headers)
        assert again.json()["reason"] == "duplicate", again.text
        body2, headers2 = signed({**base_payload, "action": "reopened"}, "pull_request", "e2e-delivery-2")
        await client.post("/api/v1/webhooks/github", content=body2, headers=headers2)
        history = (await client.get("/api/v1/pr-analyses", headers=headers)).json()
        assert history["total"] == 1, history

        print("[5] synchronize -> old analysis superseded, new head analysed")
        remote.head_sha = remote.add(HEAD2)
        remote.updated = "2026-12-01T11:00:00Z"
        body3, headers3 = signed({**base_payload, "action": "synchronize", "pull_request": remote.pr()},
                                 "pull_request", "e2e-delivery-3")
        assert (await client.post("/api/v1/webhooks/github", content=body3, headers=headers3)).status_code == 200
        detail = await wait_for_analysis(client, headers, pr_id)
        second = detail["latest_analysis"]
        assert second["status"] == "completed" and second["head_sha"] == remote.head_sha, second
        old = (await client.get(f"/api/v1/pr-analyses/{first['id']}", headers=headers)).json()
        assert old["superseded_by_newer_commits"] is True
        findings2 = (await client.get(f"/api/v1/pr-analyses/{second['id']}/findings", headers=headers)).json()
        assert not [f for f in findings2 if f["rule_id"] == "py.off-by-one-range"], "fixed loop still reported"
        report["after_fix_commit"] = sorted((f["category"], f["kind"], f["rule_id"] or f["source"]) for f in findings2)

        print("[6] forced manual re-run")
        rerun = await client.post(f"/api/v1/pull-requests/{pr_id}/analyses", json={"force": True}, headers=headers)
        assert rerun.status_code == 202 and rerun.json()["created"], rerun.text
        detail = await wait_for_analysis(client, headers, pr_id)
        assert detail["latest_analysis"]["status"] == "completed"
        history = (await client.get("/api/v1/pr-analyses", headers=headers)).json()
        report["history"] = [(h["status"], h["head_sha"][:7], h["trigger"]) for h in history["items"]]

        print("[7] graph rebuild (queued as a full re-index job)")
        rebuild = await client.post(f"{graph_url}/rebuild", headers=headers)
        assert rebuild.status_code == 202 and rebuild.json()["trigger"] == "graph", rebuild.text
        deadline = time.time() + 120
        while (await client.get(f"/api/v1/repositories/{repo_id}/index/status", headers=headers)).json()["active_job"]:
            assert time.time() < deadline
            await asyncio.sleep(1)
        job = (await client.get(f"/api/v1/repositories/{repo_id}/index/jobs/{rebuild.json()['id']}",
                                headers=headers)).json()
        assert job["status"] == "succeeded" and job["force_full"], job
        rebuilt = (await client.get(f"{graph_url}/status", headers=headers)).json()
        assert rebuilt["status"] == "ready" and rebuilt["stats"]["mode"] == "full", rebuilt
        assert rebuilt["stats"]["edges"] == gstatus["stats"]["edges"], (rebuilt["stats"], gstatus["stats"])
        report["graph_rebuild"] = {"job": job["status"], "mode": rebuilt["stats"]["mode"]}
        report["remote_calls"] = remote.calls
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db-url", default="postgresql+psycopg://postgres:postgres@localhost:5432/codelens_test")
    parser.add_argument("--redis", default="redis://localhost:6379")
    args = parser.parse_args()

    assert_disposable_database(args.db_url)
    if "app.core.config" in sys.modules:
        raise SystemExit("Refusing to run: app settings were loaded before the e2e environment was set.")
    server_holder = {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(server_holder))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    with tempfile.TemporaryDirectory() as tmp:
        env = configure_environment(port, args.db_url, args.redis, write_private_key(tmp))
        extra = {"PR_ANALYSIS_SYNC_DELAY_SECONDS": "0", "PR_ANALYSIS_LLM_ENABLED": "true",
                 "GEMINI_LLM_MODEL": "e2e-fake-gemini"}
        os.environ.update(extra)
        env.update(extra)
        os.chdir(BACKEND)

        from app.core.config import settings

        if settings.DATABASE_URL != args.db_url:  # .env must not win over the e2e database
            raise SystemExit("Refusing to run: the app resolved a different DATABASE_URL than --db-url.")
        assert_disposable_database(settings.DATABASE_URL)
        load_fixtures()
        remote = Remote()
        server_holder["remote"] = remote

        print("[0] migrating disposable database (downgrade base -> upgrade head)")
        from alembic import command
        from alembic.config import Config

        cfg = Config()
        cfg.set_main_option("script_location", str(BACKEND / "alembic"))
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")

        import redis

        redis.Redis.from_url(env["CELERY_BROKER_URL"]).flushdb()
        worker = subprocess.Popen(
            [sys.executable, "-m", "celery", "-A", "app.workers.celery_app", "worker", "--pool=solo",
             "--loglevel=WARNING", "--without-heartbeat", "--without-gossip", "--without-mingle"],
            cwd=BACKEND, env={**os.environ}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        try:
            time.sleep(4)
            assert worker.poll() is None, worker.stdout.read()
            report = asyncio.run(scenario(remote))
        except BaseException:
            worker.terminate()
            print("---- worker output ----")
            print(worker.communicate(timeout=20)[0][-6000:])
            raise
        finally:
            if worker.poll() is None:
                worker.terminate()
                try:
                    worker.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    worker.kill()
            server.shutdown()
    print("\nE2E PR RESULT: PASSED")
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
