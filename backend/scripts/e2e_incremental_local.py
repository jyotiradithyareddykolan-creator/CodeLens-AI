"""Phase 7 real-stack check: incremental indexing over several commits.

FastAPI (in-process ASGI), PostgreSQL + pgvector, Redis and TWO Celery worker processes
(so leases, supersession and fencing run across processes). GitHub and Gemini are a
local HTTP fake (see ``e2e_local.py``) that additionally serves branch refs and the
compare API. The served repository is this project's own source.

    cd backend
    venv\\Scripts\\python scripts\\e2e_incremental_local.py

Requirements: ``docker compose up -d db redis`` and a DISPOSABLE ``*_test`` database
(default ``codelens_test``; it is wiped). Redis DBs 12/13 are used and only flushed when
they hold nothing but Celery keys. Nothing is sent to GitHub or Google.
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

from e2e_local import (  # noqa: E402
    BACKEND, WEBHOOK_SECRET, FakeRemote, assert_disposable_database, configure_environment,
    load_project_snapshot, make_handler, write_private_key,
)

REDIS_DBS = (12, 13)
# Keys this script's own stack writes: Celery broker/results and the API's rate-limit counters.
CELERY_KEY_PREFIXES = ("celery", "_kombu", "unacked", "_bindings", "codelens:ratelimit:")


class FakeRemote7(FakeRemote):
    """Adds branch refs, the compare API, slow embeddings and failing trees."""

    def __init__(self):
        super().__init__()
        self.refs = {}
        self.similar = set()  # (old, new) pairs GitHub would report as renamed-with-changes
        self.embed_delay = 0.0
        self.missing_trees = set()

    def push(self, files: dict, branch: str = "main") -> str:
        sha = self.add_commit(files)
        self.refs[branch] = sha
        return sha


def make_handler7(remote: FakeRemote7):
    base = make_handler(remote)

    class Handler(base):
        def do_POST(self):
            if urlparse(self.path).path.endswith(":batchEmbedContents") and remote.embed_delay:
                time.sleep(remote.embed_delay)
            return super().do_POST()

        def do_GET(self):
            parts = urlparse(self.path).path.strip("/").split("/")
            assert self.headers.get("Authorization") == "Bearer ghs_e2e_installation_token"
            if len(parts) >= 5 and parts[3] == "commits":
                ref = "/".join(parts[4:])
                sha = remote.refs.get(ref) or (ref if ref in remote.commits else None)
                return self._send(200, sha.encode(), "text/plain") if sha else self._send(404, {"message": "No commit"})
            if len(parts) == 5 and parts[3] == "compare":
                base_sha, _, head_sha = parts[4].partition("...")
                if base_sha not in remote.commits or head_sha not in remote.commits:
                    return self._send(404, {"message": "Not Found"})
                return self._send(200, compare(remote, base_sha, head_sha))
            if len(parts) == 6 and parts[3:5] == ["git", "trees"] and parts[5] in remote.missing_trees:
                return self._send(404, {"message": "Not Found"})
            return super().do_GET()

    return Handler


def compare(remote: FakeRemote7, base_sha: str, head_sha: str) -> dict:
    """GitHub-style compare: renames are identical blobs or pairs marked as similar."""
    old, new = remote.commits[base_sha], remote.commits[head_sha]
    removed = [p for p in old if p not in new]
    added = [p for p in new if p not in old]
    files = []
    for path in list(added):
        match = next((r for r in removed if old[r] == new[path] or (r, path) in remote.similar), None)
        if match:
            removed.remove(match)
            added.remove(path)
            files.append({"filename": path, "previous_filename": match, "status": "renamed"})
    files += [{"filename": p, "status": "added"} for p in added]
    files += [{"filename": p, "status": "removed"} for p in removed]
    files += [{"filename": p, "status": "modified"} for p in new if p in old and old[p] != new[p]]
    return {"status": "ahead", "files": files}


def guard_redis(env: dict) -> None:
    import redis

    for db in REDIS_DBS:
        client = redis.Redis.from_url(f"{env['_redis_base']}/{db}")
        foreign = [k for k in client.scan_iter(count=500) if not k.decode(errors="replace").startswith(
            CELERY_KEY_PREFIXES)]
        if foreign:
            raise SystemExit(f"Refusing to run: Redis DB {db} holds foreign keys (e.g. {foreign[0]!r}).")
        client.flushdb()


def start_worker(name: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "celery", "-A", "app.workers.celery_app", "worker", "--pool=solo", "-n",
         f"{name}@e2e", "--loglevel=WARNING", "--without-heartbeat", "--without-gossip", "--without-mingle"],
        cwd=BACKEND, env={**os.environ}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )


class Run:
    """Counts what one indexing run cost on the fake remote."""

    def __init__(self, remote):
        self.remote, self.before = remote, dict(remote.calls)

    def delta(self) -> dict:
        return {k: self.remote.calls[k] - self.before[k] for k in self.before}


def measure(job: dict, cost: dict) -> dict:
    s = job.get("stats") or {}
    return {
        "mode": job.get("mode"), "duration_ms": job.get("duration_ms"),
        "files_total": s.get("files_total"), "files_downloaded": cost["blobs"], "files_parsed": s.get("files_parsed"),
        "chunks_created": s.get("chunks_created"), "chunks_reused": s.get("chunks_reused"),
        "embedding_api_calls": cost["embed_requests"], "texts_embedded": cost["embedded_texts"],
        "embeddings_generated": s.get("embeddings_generated"), "embeddings_reused": s.get("embeddings_reused"),
        "graph_mode": s.get("graph_mode"), "graph_ms": s.get("graph_ms"), "tree_requests": cost["trees"],
        "timings": s.get("timings"),
    }


async def scenario(remote: FakeRemote7, commits: dict, paths: dict) -> dict:
    import httpx
    from sqlalchemy import func, select

    from app.core.security import create_access_token
    from app.database.session import AsyncSessionLocal
    from app.main import app
    from app.models import CodeChunk, CodeSymbol, Dependency, GitHubInstallation, IndexedFile, Repository, User
    from tests.graph_helpers import edges, normalized

    async with AsyncSessionLocal() as s:
        user = User(github_id=515151, username="e2e7-user")
        s.add(user)
        await s.flush()
        inst = GitHubInstallation(user_id=user.id, installation_id=878787, account_login="e2e7-org")
        s.add(inst)
        await s.flush()
        repo = Repository(installation_id=inst.id, github_repo_id=333444, name="codelens", owner="e2e7-org",
                          full_name="e2e7-org/codelens", default_branch="main")
        s.add(repo)
        await s.commit()
        repo_id, user_id = repo.id, user.id
    headers = {"Authorization": f"Bearer {create_access_token(str(user_id))}"}
    report, checks = {}, {}

    async def status(client):
        return (await client.get(f"/api/v1/repositories/{repo_id}/index/status", headers=headers)).json()

    async def settle(client, commit, timeout=300):
        """Wait until ``commit`` is published (or the latest job failed) and nothing is active."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            st = await status(client)
            latest = st["latest_job"]
            if not st["active_job"] and latest and (st["last_indexed_commit"] == commit or latest["status"] == "failed"):
                return st
            await asyncio.sleep(1.0)
        raise TimeoutError(f"commit {commit[:10]} was not settled in time")

    async def push(client, sha):
        remote.refs["main"] = sha
        payload = json.dumps({"ref": "refs/heads/main", "after": sha,
                              "repository": {"id": 333444, "full_name": "e2e7-org/codelens"}}).encode()
        signature = "sha256=" + hmac.new(WEBHOOK_SECRET.encode(), payload, hashlib.sha256).hexdigest()
        hook = await client.post("/api/v1/webhooks/github", content=payload, headers={
            "X-GitHub-Event": "push", "X-GitHub-Delivery": str(uuid.uuid4()), "X-Hub-Signature-256": signature,
            "Content-Type": "application/json"})
        assert hook.status_code == 200, hook.text

    async def graph_state():
        async with AsyncSessionLocal() as s:
            r = await s.get(Repository, repo_id)
            live = set((await s.execute(select(IndexedFile.file_path).where(IndexedFile.repository_id == repo_id)))
                       .scalars())
            resolved_targets = set((await s.execute(select(Dependency.target_path).where(
                Dependency.repository_id == repo_id, Dependency.target_path.is_not(None)))).scalars())
            orphan_symbols = (await s.execute(select(func.count()).select_from(CodeSymbol).where(
                CodeSymbol.repository_id == repo_id, ~CodeSymbol.file_id.in_(
                    select(IndexedFile.id).where(IndexedFile.repository_id == repo_id))))).scalar_one()
            orphan_chunks = (await s.execute(select(func.count()).select_from(CodeChunk).where(
                CodeChunk.repository_id == repo_id, ~CodeChunk.file_id.in_(
                    select(IndexedFile.id).where(IndexedFile.repository_id == repo_id))))).scalar_one()
            graph = normalized(await edges(s, repo_id, kinds=("CALLS", "INHERITS", "IMPLEMENTS", "IMPORTS")))
            return {"graph_commit": r.graph_commit_sha, "indexed_commit": r.last_indexed_commit,
                    "dangling_targets": sorted(resolved_targets - live), "orphan_symbols": orphan_symbols,
                    "orphan_chunks": orphan_chunks, "edges": graph}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://e2e") as client:
        # 1. Initial indexing (API -> Redis -> Celery).
        print("[1] initial indexing", flush=True)
        cost = Run(remote)
        assert (await client.post(f"/api/v1/repositories/{repo_id}/index", headers=headers)).status_code == 202
        st = await settle(client, commits["v1"])
        job = st["latest_job"]
        assert job["status"] == "succeeded" and job["mode"] == "initial", job
        report["initial"] = measure(job, cost.delta())
        checks["1_initial_indexing"] = st["total_files"] > 40 and st["indexed_ref"] == "main"

        # 2-4. One modified file, pushed through a signed webhook.
        print("[2] single-file modification via push webhook", flush=True)
        cost = Run(remote)
        await push(client, commits["v2"])
        st = await settle(client, commits["v2"])
        job, used = st["latest_job"], cost.delta()
        report["incremental_single_file"] = measure(job, used)
        s = job["stats"]
        checks["2_only_changed_file_indexed"] = (job["mode"] == "incremental" and s["files_modified"] == 1
                                                 and s["files_parsed"] == 1 and used["blobs"] == 1)
        checks["3_unchanged_not_reparsed"] = s["files_not_parsed"] == s["files_total"] - 1
        checks["4_unchanged_embeddings_reused"] = (s["embeddings_reused"] > 0
                                                   and used["embedded_texts"] == s["embeddings_generated"]
                                                   and s["embeddings_generated"] < s["embeddings_reused"])

        # 5. Deletion.
        print("[3] file deletion", flush=True)
        await push(client, commits["v3"])
        st = await settle(client, commits["v3"])
        job = st["latest_job"]
        listed = (await client.get(f"/api/v1/repositories/{repo_id}/index/files",
                                   params={"q": Path(paths["deleted"]).stem}, headers=headers)).json()
        gs = await graph_state()
        checks["5_deleted_files_cleaned"] = (job["stats"]["files_deleted"] == 1
                                             and paths["deleted"] not in [f["file_path"] for f in listed]
                                             and paths["deleted"] not in gs["dangling_targets"]
                                             and gs["orphan_chunks"] == 0 and gs["orphan_symbols"] == 0)

        # 6. Pure rename + rename with modification.
        print("[4] renames", flush=True)
        cost = Run(remote)
        await push(client, commits["v4"])
        st = await settle(client, commits["v4"])
        job, used = st["latest_job"], cost.delta()
        s = job["stats"]
        report["renames"] = {"renames": s.get("renames"), "files_moved_without_parsing": s["files_moved_without_parsing"],
                             "files_parsed": s["files_parsed"], "blob_downloads": used["blobs"],
                             "rename_detection": s["change_detection"].get("rename_detection")}
        names = set()
        for key in ("moved_to", "renamed_to", "moved_from", "renamed_from"):
            names |= {f["file_path"] for f in (await client.get(
                f"/api/v1/repositories/{repo_id}/index/files", params={"q": paths[key]}, headers=headers)).json()}
        gs = await graph_state()
        checks["6_renames_handled"] = (s["files_renamed"] == 2 and s["files_moved_without_parsing"] == 1
                                       and s["files_parsed"] == 1 and used["blobs"] == 1
                                       and {paths["moved_to"], paths["renamed_to"]} <= names
                                       and not {paths["moved_from"], paths["renamed_from"]} & names
                                       and not {paths["moved_from"], paths["renamed_from"]} & set(gs["dangling_targets"]))

        # 7. Two commits in quick succession: the second arrives while the first job runs.
        print("[5] rapid pushes (v5 then v6 while v5 is running)", flush=True)
        remote.embed_delay = 2.0
        await push(client, commits["v5"])
        deadline = time.time() + 60
        while (st := await status(client))["active_job"] is None or st["active_job"]["status"] != "running":
            assert time.time() < deadline, "v5 job never started"
            await asyncio.sleep(0.2)
        v5_job = st["active_job"]["id"]
        await push(client, commits["v6"])
        st = await settle(client, commits["v6"], timeout=400)
        remote.embed_delay = 0.0
        jobs = (await client.get(f"/api/v1/repositories/{repo_id}/index/jobs", params={"limit": 20},
                                 headers=headers)).json()
        first = next(j for j in jobs if j["id"] == v5_job)
        published = [j for j in jobs if j["status"] == "succeeded"]
        latest_publish = max(published, key=lambda j: j["finished_at"])
        report["rapid_pushes"] = {"v5_job": {"status": first["status"], "mode": first["mode"],
                                             "commit": first["commit_sha"][:10],
                                             "superseded_by": first["superseded_by_id"]},
                                  "last_published_commit": latest_publish["commit_sha"][:10]}
        checks["7_no_stale_publish"] = (st["last_indexed_commit"] == commits["v6"]
                                        and latest_publish["commit_sha"] == commits["v6"]
                                        and st["graph_commit_sha"] == commits["v6"]
                                        and (first["status"] == "superseded" or first["commit_sha"] == commits["v6"]
                                             or first["finished_at"] < latest_publish["started_at"]))

        # 10. No-op run, requested five times at once (one job).
        print("[6] no-op run (5 simultaneous requests)", flush=True)
        cost = Run(remote)
        responses = await asyncio.gather(*[client.post(f"/api/v1/repositories/{repo_id}/index", headers=headers)
                                           for _ in range(5)])
        ids = {r.json()["id"] for r in responses if r.status_code in (200, 202)}
        st = await settle(client, commits["v6"])
        job, used = st["latest_job"], cost.delta()
        report["noop"] = measure(job, used)
        report["noop"]["simultaneous_requests_jobs_created"] = len(ids)
        checks["10_noop_does_no_work"] = (job["mode"] == "noop" and len(ids) == 1 and used["blobs"] == 0
                                          and used["embed_requests"] == 0 and job["stats"]["files_parsed"] == 0)

        # 9. Graph matches the published commit and equals a full rebuild at the same commit.
        print("[7] full rebuild at the same commit (graph comparison + performance)", flush=True)
        incremental_graph = await graph_state()
        cost = Run(remote)
        started = await client.post(f"/api/v1/repositories/{repo_id}/index", headers=headers,
                                    json={"force_full": True})
        assert started.status_code == 202, started.text
        await asyncio.sleep(1)
        st = await settle(client, commits["v6"])
        job = st["latest_job"]
        assert job["mode"] == "full", job
        report["full_rebuild_warm_cache"] = measure(job, cost.delta())
        rebuilt_graph = await graph_state()
        checks["9_graph_matches_published_commit"] = (
            incremental_graph["graph_commit"] == incremental_graph["indexed_commit"] == commits["v6"]
            and not incremental_graph["dangling_targets"] and incremental_graph["edges"] == rebuilt_graph["edges"]
            and st["graph_status"] == "ready")
        report["graph"] = {"edges_compared": len(rebuilt_graph["edges"]),
                           "incremental_equals_full_rebuild": incremental_graph["edges"] == rebuilt_graph["edges"],
                           "dangling_targets": len(incremental_graph["dangling_targets"])}

        # 8. A failing job keeps the last good snapshot.
        print("[8] failing job (tree unavailable) preserves the snapshot", flush=True)
        before = await status(client)
        remote.missing_trees.add(commits["v7"])
        await push(client, commits["v7"])
        st = await settle(client, commits["v7"])
        search = await client.get(f"/api/v1/repositories/{repo_id}/search", params={"q": "indexing job lease",
                                                                                    "limit": 3}, headers=headers)
        checks["8_failure_preserves_snapshot"] = (
            st["latest_job"]["status"] == "failed" and st["last_indexed_commit"] == commits["v6"]
            and st["total_files"] == before["total_files"] and st["total_chunks"] == before["total_chunks"]
            and st["graph_commit_sha"] == commits["v6"] and search.status_code == 200
            and bool(search.json()["results"]))
        report["failure"] = {"error": st["latest_job"]["error_message"], "target_left": st["target_commit_sha"][:10]}
    report["checks"] = checks
    report["remote_calls"] = remote.calls
    from app.database.session import async_engine

    await async_engine.dispose()  # close pooled connections while the event loop is alive
    return report


def build_commits(remote: FakeRemote7) -> tuple:
    v1 = load_project_snapshot()
    py = sorted(p for p in v1 if p.startswith("backend/app/") and p.endswith(".py") and "__init__" not in p)
    modified, deleted, moved, renamed = "backend/app/indexing/tokens.py", py[3], py[7], py[11]
    many = [p for p in py if p not in (modified, deleted, moved, renamed)][20:50]
    assert modified in v1 and len(many) == 30
    paths = {"modified": modified, "deleted": deleted, "moved_from": moved, "renamed_from": renamed,
             "moved_to": moved.replace("backend/app/", "backend/app/moved/"),
             "renamed_to": renamed.replace(".py", "_renamed.py")}
    commits = {"v1": remote.push(v1)}
    v2 = dict(v1)
    v2[modified] = v1[modified] + b"\n\ndef e2e7_marker():\n    return 'changed'\n"
    commits["v2"] = remote.push(v2)
    v3 = dict(v2)
    v3.pop(deleted)
    commits["v3"] = remote.push(v3)
    v4 = dict(v3)
    v4[paths["moved_to"]] = v4.pop(moved)
    v4[paths["renamed_to"]] = v4.pop(renamed) + b"\n\n# renamed with a change\n"
    remote.similar.add((renamed, paths["renamed_to"]))
    commits["v4"] = remote.push(v4)
    v5 = dict(v4)
    for p in many:  # enough work that the v6 push lands while this job runs
        v5[p] = v4[p] + b"\n\ndef e2e7_v5_marker():\n    return 5\n"
    commits["v5"] = remote.push(v5)
    v6 = dict(v5)
    v6[modified] = v5[modified] + b"\n\ndef e2e7_v6_marker():\n    return 6\n"
    commits["v6"] = remote.push(v6)
    v7 = dict(v6)
    v7[modified] = v6[modified] + b"\n# v7\n"
    commits["v7"] = remote.add_commit(v7)  # pushed later; its tree is made unavailable
    remote.refs["main"] = commits["v1"]
    return commits, paths


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db-url", default="postgresql+psycopg://postgres:postgres@localhost:5432/codelens_test")
    parser.add_argument("--redis", default="redis://localhost:6379")
    args = parser.parse_args()
    assert_disposable_database(args.db_url)

    remote = FakeRemote7()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler7(remote))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    commits, paths = build_commits(remote)

    with tempfile.TemporaryDirectory() as tmp:
        env = configure_environment(server.server_address[1], args.db_url, args.redis, write_private_key(tmp))
        env.update({"REDIS_URL": f"{args.redis}/{REDIS_DBS[0]}", "CELERY_BROKER_URL": f"{args.redis}/{REDIS_DBS[0]}",
                    "CELERY_RESULT_BACKEND": f"{args.redis}/{REDIS_DBS[1]}"})
        os.environ.update(env)
        env["_redis_base"] = args.redis
        sys.path.insert(0, str(BACKEND))
        os.chdir(BACKEND)

        from app.core.config import settings

        if settings.DATABASE_URL != args.db_url:  # .env must not win over the e2e database
            raise SystemExit("Refusing to run: the app resolved a different DATABASE_URL than --db-url.")
        assert_disposable_database(settings.DATABASE_URL)
        print("[0] migrating disposable database (downgrade base -> upgrade head)", flush=True)
        from alembic import command
        from alembic.config import Config

        cfg = Config()
        cfg.set_main_option("script_location", str(BACKEND / "alembic"))
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")
        guard_redis(env)

        workers = [start_worker("w1"), start_worker("w2")]
        try:
            time.sleep(5)
            for w in workers:
                assert w.poll() is None, w.stdout.read()
            report = asyncio.run(scenario(remote, commits, paths))
        except BaseException:
            for w in workers:
                w.terminate()
                print("---- worker output ----")
                print(w.communicate(timeout=20)[0][-5000:])
            raise
        finally:
            for w in workers:
                if w.poll() is None:
                    w.terminate()
                    try:
                        w.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        w.kill()
            server.shutdown()
    failed = [name for name, ok in report["checks"].items() if not ok]
    print(json.dumps(report, indent=2, default=str))
    print(f"\nE2E PHASE 7 RESULT: {'PASSED' if not failed else 'FAILED: ' + ', '.join(failed)}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
