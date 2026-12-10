"""Local end-to-end check: a Celery worker is killed in the middle of an indexing job.

Real API, real Celery workers, real Redis and PostgreSQL; GitHub and Gemini are the
local fake from e2e_local.py (nothing is sent to GitHub or Google). Lease and stale
timeouts are shortened so recovery is observable in minutes:
``INDEX_LEASE_SECONDS=20``, ``INDEX_STALE_JOB_MINUTES=1``.

Scenario: worker A starts indexing -> A is killed (hard, no cleanup) while embedding
-> worker B starts -> watch whether the job recovers on its own -> if not, the user
presses "Index" again -> the snapshot is published once, from the right commit, and no
job is left stuck.

    cd backend
    venv\\Scripts\\python scripts\\e2e_worker_crash_local.py --redis-dbs 10 11 \\
        --db-url postgresql+psycopg://postgres:postgres@localhost:5432/codelens_hardening_test
"""

import argparse
import asyncio
import json
import os
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from e2e_incremental_local import FakeRemote7, make_handler7  # noqa: E402
from e2e_local import (  # noqa: E402
    BACKEND, add_redis_arguments, assert_disposable_database, configure_environment, load_project_snapshot,
    prepare_redis, write_private_key,
)

LOG_DIR = Path(tempfile.gettempdir()) / "codelens_e2e_crash"


def start_worker(name: str):
    """Start a Celery worker whose output goes to a file.

    An unread stdout pipe fills up (a few KB on Windows) and blocks the worker on its
    next log line, which looks exactly like a hung worker.
    """
    import subprocess

    LOG_DIR.mkdir(exist_ok=True)
    log = open(LOG_DIR / f"worker_{name}.log", "w", encoding="utf-8")
    return subprocess.Popen(
        [sys.executable, "-m", "celery", "-A", "app.workers.celery_app", "worker", "--pool=solo", "-n",
         f"{name}@e2e", "--loglevel=WARNING", "--without-heartbeat", "--without-gossip", "--without-mingle"],
        cwd=BACKEND, env={**os.environ}, stdout=log, stderr=subprocess.STDOUT, text=True,
    )


OBSERVE_SECONDS = 150  # > lease (20 s) + stale window (60 s) + worker start-up


async def scenario(remote: FakeRemote7, head: str, workers: list) -> dict:
    import httpx

    from app.database.session import AsyncSessionLocal
    from app.main import app
    from app.models import GitHubInstallation, Repository, User
    from app.services.session_service import issue_session

    async with AsyncSessionLocal() as s:
        user = User(github_id=919191, username="crash-user")
        s.add(user)
        await s.flush()
        inst = GitHubInstallation(user_id=user.id, installation_id=987654, account_login="e2e-org")
        s.add(inst)
        await s.flush()
        repo = Repository(installation_id=inst.id, github_repo_id=111222, name="codelens", owner="e2e-org",
                          full_name="e2e-org/codelens", default_branch="main")
        s.add(repo)
        await s.commit()
        repo_id = repo.id
        headers = {"Authorization": f"Bearer {await issue_session(s, user)}"}
    report = {}
    base = f"/api/v1/repositories/{repo_id}"

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://e2e", timeout=60) as c:
        async def status():
            return (await c.get(f"{base}/index/status", headers=headers)).json()

        print("[1] worker A starts indexing (embeddings slowed down)", flush=True)
        remote.embed_delay = 1.5
        assert (await c.post(f"{base}/index", headers=headers)).status_code == 202
        deadline = time.time() + 120
        while True:
            st = await status()
            job = st.get("active_job") or {}
            if job.get("status") == "running" and remote.calls["embed_requests"] >= 2:
                break  # mid-embedding: some batches done, more to come
            assert time.time() < deadline, f"job never started embedding: {job}"
            await asyncio.sleep(0.5)
        crashed_id = job["id"]
        print(f"    running at {job['progress']:.1f}% ({job['phase']}) -> killing worker A", flush=True)
        workers[0].kill()
        workers[0].wait(timeout=30)
        killed_at = time.time()
        remote.embed_delay = 0.0

        print("[2] worker B starts; watching whether the job recovers by itself", flush=True)
        workers.append(start_worker("b"))
        seen = []
        recovered_by_itself = False
        while time.time() - killed_at < OBSERVE_SECONDS:
            st = await status()
            job = st.get("active_job") or st.get("latest_job") or {}
            label = (job.get("id") == crashed_id, job.get("status"), job.get("phase"))
            if not seen or seen[-1][1:] != label:
                seen.append((round(time.time() - killed_at), *label))
                print(f"    t+{seen[-1][0]:>3}s same_job={label[0]} status={label[1]} phase={label[2]}", flush=True)
            if not st.get("active_job") and st.get("last_indexed_commit") == head:
                recovered_by_itself = True
                break
            await asyncio.sleep(3)
        report["observed_after_kill"] = seen
        report["recovered_without_user_action"] = recovered_by_itself
        report["seconds_until_recovered_or_observation_end"] = round(time.time() - killed_at)

        if not recovered_by_itself:
            print("[3] the user presses Index again", flush=True)
            pressed = time.time()
            again = await c.post(f"{base}/index", headers=headers)
            report["index_again_http"] = again.status_code
            assert again.status_code in (200, 202), again.text
            while (await status()).get("active_job"):
                assert time.time() - pressed < 300, "indexing after the crash did not finish"
                await asyncio.sleep(2)
            report["seconds_from_user_action_to_published"] = round(time.time() - pressed)

        st = await status()
        jobs = (await c.get(f"{base}/index/jobs", headers=headers, params={"limit": 20})).json()
        report["final"] = {"published_commit_is_head": st.get("last_indexed_commit") == head,
                           "active_job": bool(st.get("active_job")),
                           "jobs": [(j["id"] == crashed_id, j["status"], j.get("mode")) for j in jobs],
                           "total_files": st.get("total_files")}
        assert st.get("last_indexed_commit") == head, st
        assert not st.get("active_job"), st
        crashed = next(j for j in jobs if j["id"] == crashed_id)
        assert crashed["status"] in ("failed", "succeeded"), crashed  # never left "running"
        assert sum(1 for j in jobs if j["status"] == "succeeded") >= 1
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db-url", default="postgresql+psycopg://postgres:postgres@localhost:5432/codelens_hardening_test")
    add_redis_arguments(parser, (10, 11))
    args = parser.parse_args()
    assert_disposable_database(args.db_url)

    remote = FakeRemote7()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler7(remote))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    head = remote.push(load_project_snapshot())

    with tempfile.TemporaryDirectory() as tmp:
        configure_environment(server.server_address[1], args.db_url, args.redis, write_private_key(tmp),
                              args.redis_dbs)
        os.environ.update({"INDEX_LEASE_SECONDS": "20", "INDEX_STALE_JOB_MINUTES": "1"})
        sys.path.insert(0, str(BACKEND))
        os.chdir(BACKEND)
        from app.core.config import settings

        if settings.DATABASE_URL != args.db_url:
            raise SystemExit("Refusing to run: the app resolved a different DATABASE_URL than --db-url.")
        assert_disposable_database(settings.DATABASE_URL)
        print(f"    worker logs: {LOG_DIR}", flush=True)
        print("[0] migrating disposable database (downgrade base -> upgrade head)", flush=True)
        from alembic import command
        from alembic.config import Config

        cfg = Config()
        cfg.set_main_option("script_location", str(BACKEND / "alembic"))
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")
        prepare_redis(args.redis, args.redis_dbs)

        workers = [start_worker("a")]
        try:
            time.sleep(4)
            report = asyncio.run(scenario(remote, head, workers))
        finally:
            for w in workers:
                if w.poll() is None:
                    w.terminate()
                    try:
                        w.wait(timeout=20)
                    except Exception:  # noqa: BLE001
                        w.kill()
            server.shutdown()
    print(json.dumps(report, indent=2), flush=True)
    print("\nE2E WORKER CRASH RESULT: PASSED", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
