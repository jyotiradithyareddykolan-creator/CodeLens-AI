"""Phase 6 M3: graph API (auth, isolation, limits) and the impact engine."""

import pytest
from httpx import AsyncClient
from sqlalchemy import event

from app.core.rate_limit import graph_query_rate_limiter, graph_rebuild_rate_limiter
from app.graph import impact as impact_mod
from app.indexing import jobs as job_service
from app.models import IndexingJob, Repository
from tests.graph_helpers import C1, PY_FILES, TS_FILES, apply
from tests.helpers import make_user_with_installation

pytestmark = pytest.mark.asyncio
FILES = {**PY_FILES, **TS_FILES}


@pytest.fixture(autouse=True)
def _limits():
    graph_query_rate_limiter.reset()
    graph_rebuild_rate_limiter.reset()
    yield
    graph_query_rate_limiter.reset()
    graph_rebuild_rate_limiter.reset()


@pytest.fixture
def dispatched(monkeypatch):
    calls = []
    monkeypatch.setattr(job_service, "dispatch_index_job", lambda job_id: calls.append(job_id) or f"celery-{job_id}")
    return calls


async def setup(db_session, n=1, files=FILES):
    user, inst, headers = await make_user_with_installation(db_session, n, f"user{n}", 10 * n, account_login=f"org{n}")
    repo = Repository(installation_id=inst.id, github_repo_id=100 * n, name="r", owner=f"org{n}",
                      full_name=f"org{n}/r{n}")
    db_session.add(repo)
    await db_session.commit()
    if files:
        await apply(db_session, repo.id, files, C1)
        repo.last_indexed_commit, repo.is_indexed, repo.indexing_status = C1, True, "completed"
        await db_session.commit()
    return repo, headers


def url(repo, tail):
    return f"/api/v1/repositories/{repo.id}/graph/{tail}"


async def impact(client, repo, headers, targets, **kw):
    response = await client.post(url(repo, "impact"), json={"targets": targets, **kw}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


GETS = ["status", "overview", "search?q=a", "neighborhood?path=pkg/util.py", "callers?path=pkg/util.py&qualified_name=fmt",
        "callees?path=pkg/util.py", "dependents?path=pkg/util.py", "unresolved"]


async def test_graph_endpoints_require_authentication(client: AsyncClient, db_session):
    repo, _ = await setup(db_session, files=None)
    for tail in GETS:
        assert (await client.get(url(repo, tail))).status_code == 401, tail
    assert (await client.post(url(repo, "impact"), json={"targets": [{"file_path": "a"}]})).status_code == 401
    assert (await client.post(url(repo, "rebuild"))).status_code == 401


async def test_other_users_get_404(client: AsyncClient, db_session, dispatched):
    repo, _ = await setup(db_session, 1)
    _, intruder = await setup(db_session, 2, files=None)
    for tail in GETS:
        assert (await client.get(url(repo, tail), headers=intruder)).status_code == 404, tail
    response = await client.post(url(repo, "impact"), json={"targets": [{"file_path": "pkg/util.py"}]},
                                 headers=intruder)
    assert response.status_code == 404
    assert (await client.post(url(repo, "rebuild"), headers=intruder)).status_code == 404
    assert dispatched == []


async def test_status_and_rebuild_queue_a_full_reindex(client: AsyncClient, db_session, dispatched):
    repo, headers = await setup(db_session)
    body = (await client.get(url(repo, "status"), headers=headers)).json()
    assert body["status"] == "ready" and body["is_current"] and body["graph_commit_sha"] == C1
    assert body["stats"]["files"] == len(FILES)

    response = await client.post(url(repo, "rebuild"), headers=headers)
    assert response.status_code == 202
    job = await db_session.get(IndexingJob, __import__("uuid").UUID(response.json()["id"]))
    assert job.force_full and job.trigger == "graph" and len(dispatched) == 1
    # A second request returns the active job instead of queueing another.
    again = await client.post(url(repo, "rebuild"), headers=headers)
    assert again.status_code == 200 and again.json()["id"] == response.json()["id"] and len(dispatched) == 1

    repo.graph_status = "needs_rebuild"
    await db_session.commit()
    body = (await client.get(url(repo, "status"), headers=headers)).json()
    assert body["status"] == "building" and body["active_job"]["trigger"] == "graph"


async def test_rebuild_is_rate_limited(client: AsyncClient, db_session, dispatched, monkeypatch):
    repo, headers = await setup(db_session, files=None)
    monkeypatch.setattr(graph_rebuild_rate_limiter, "limit", 1)
    assert (await client.post(url(repo, "rebuild"), headers=headers)).status_code == 202
    limited = await client.post(url(repo, "rebuild"), headers=headers)
    assert limited.status_code == 429 and "Retry-After" in limited.headers


async def test_status_reports_stale_and_old_versions(client: AsyncClient, db_session):
    repo, headers = await setup(db_session)
    repo.last_indexed_commit = "9" * 40
    await db_session.commit()
    assert (await client.get(url(repo, "status"), headers=headers)).json()["status"] == "stale"
    repo.last_indexed_commit, repo.graph_version = C1, 0
    await db_session.commit()
    assert (await client.get(url(repo, "status"), headers=headers)).json()["status"] == "needs_rebuild"
    empty, headers2 = await setup(db_session, 3, files=None)
    assert (await client.get(url(empty, "status"), headers=headers2)).json()["status"] == "none"


async def test_overview_modules_and_files(client: AsyncClient, db_session):
    repo, headers = await setup(db_session)
    body = (await client.get(url(repo, "overview"), headers=headers)).json()
    keys = {n["key"] for n in body["nodes"]}
    assert {"module:pkg", "module:app", "module:web", "module:tests"} <= keys
    assert {"source": "module:app", "target": "module:pkg"} in [
        {"source": e["source"], "target": e["target"]} for e in body["edges"]]
    assert all(e["type"] == "DEPENDS_ON" for e in body["edges"])
    files = (await client.get(url(repo, "overview?level=file&limit=3"), headers=headers)).json()
    assert len(files["nodes"]) == 3 and files["truncated"] and files["total_files"] == len(FILES)
    assert ["app/a.py", "app/b.py"] in body["cycles"]
    assert (await client.get(url(repo, "overview?limit=0"), headers=headers)).status_code == 422


async def test_search_files_and_symbols_with_pagination(client: AsyncClient, db_session):
    repo, headers = await setup(db_session)
    body = (await client.get(url(repo, "search?q=fmt"), headers=headers)).json()
    assert body["items"][0]["key"] == "pkg/util.py::fmt" and body["items"][0]["fan_in"] == 2
    files = (await client.get(url(repo, "search?q=util&kind=file"), headers=headers)).json()
    assert [n["key"] for n in files["items"]] == ["pkg/util.py", "web/util.ts", "tests/test_util.py"]
    page1 = (await client.get(url(repo, "search?q=e&limit=2"), headers=headers)).json()
    page2 = (await client.get(url(repo, "search?q=e&limit=2&offset=2"), headers=headers)).json()
    assert page1["total"] == page2["total"] > 4
    assert not {n["key"] for n in page1["items"]} & {n["key"] for n in page2["items"]}
    # LIKE wildcards are literal.
    assert (await client.get(url(repo, "search?q=%25"), headers=headers)).json()["total"] == 0
    assert (await client.get(url(repo, f"search?q={'x' * 201}"), headers=headers)).status_code == 422


async def test_neighborhood_of_symbol_and_file(client: AsyncClient, db_session):
    repo, headers = await setup(db_session)
    body = (await client.get(url(repo, "neighborhood?path=pkg/util.py&qualified_name=fmt"), headers=headers)).json()
    keys = {n["key"] for n in body["nodes"]}
    assert {"pkg/util.py::fmt", "app/service.py::run", "tests/test_util.py::test_fmt", "pkg/util.py"} <= keys
    calls = [e for e in body["edges"] if e["type"] == "CALLS"]
    assert {(e["source"], e["target"]) for e in calls} == {("app/service.py::run", "pkg/util.py::fmt"),
                                                           ("tests/test_util.py::test_fmt", "pkg/util.py::fmt")}
    assert all(not e["possible"] for e in calls)

    # Possible relationships only on request; hidden sites are counted, never drawn.
    run = "neighborhood?path=app/service.py&qualified_name=run&direction=down"
    plain = (await client.get(url(repo, run), headers=headers)).json()
    assert not any(e["possible"] for e in plain["edges"])
    assert plain["hidden"]["unresolved"] >= 1 and plain["hidden"]["external"] >= 1
    possible = (await client.get(url(repo, run + "&include_possible=true"), headers=headers)).json()
    flagged = {e["target"] for e in possible["edges"] if e["possible"]}
    assert {"pkg/models.py::Base.check", "pkg/models.py::User.check", "pkg/models.py::User.rename"} & flagged

    files = (await client.get(url(repo, "neighborhood?path=pkg/util.py&types=IMPORTS"), headers=headers)).json()
    assert {e["source"] for e in files["edges"]} >= {"tests/test_util.py", "app/service.py"}
    assert all(e["type"] == "IMPORTS" for e in files["edges"])
    assert (await client.get(url(repo, "neighborhood?path=nope.py"), headers=headers)).status_code == 404
    assert (await client.get(url(repo, "neighborhood?path=pkg/util.py&types=BOGUS"), headers=headers)).status_code == 422
    assert (await client.get(url(repo, "neighborhood?path=pkg/util.py&depth=4"), headers=headers)).status_code == 422


async def test_neighborhood_respects_node_limit(client: AsyncClient, db_session):
    repo, headers = await setup(db_session)
    body = (await client.get(url(repo, "neighborhood?path=pkg/util.py&depth=3&limit=2"), headers=headers)).json()
    assert len(body["nodes"]) <= 2 and body["truncated"]


async def test_callers_callees_dependents_unresolved(client: AsyncClient, db_session):
    repo, headers = await setup(db_session)
    callers = (await client.get(url(repo, "callers?path=pkg/models.py&qualified_name=Base.check"),
                                headers=headers)).json()
    by_caller = {i["node"]["key"]: i for i in callers["items"]}
    assert by_caller["pkg/models.py::Base.save"]["resolution"] == "resolved"
    assert by_caller["pkg/models.py::User.check"]["call_form"] == "super"
    assert by_caller["app/service.py::run"]["possible"] and by_caller["app/service.py::run"]["resolution"] == "ambiguous"
    confirmed = (await client.get(url(repo, "callers?path=pkg/models.py&qualified_name=Base.check"
                                            "&include_possible=false"), headers=headers)).json()
    assert "app/service.py::run" not in {i["node"]["key"] for i in confirmed["items"]}

    callees = (await client.get(url(repo, "callees?path=app/service.py&qualified_name=run&limit=50"),
                                headers=headers)).json()
    states = {i["target_name"]: i["resolution"] for i in callees["items"]}
    assert states["missing_fn"] == "unresolved" and states["len"] == "external" and states["h"] == "resolved"
    assert next(i for i in callees["items"] if i["target_name"] == "h")["node"]["key"] == "pkg/util.py::helper"
    page = (await client.get(url(repo, "callees?path=app/service.py&qualified_name=run&limit=3&offset=3"),
                             headers=headers)).json()
    assert len(page["items"]) == 3 and page["total"] == callees["total"]

    deps = (await client.get(url(repo, "dependents?path=pkg/util.py&depth=2"), headers=headers)).json()
    depth = {i["node"]["key"]: i["depth"] for i in deps["items"]}
    assert depth["pkg/__init__.py"] == 1 and depth["app/service.py"] == 1 and depth["tests/test_util.py"] == 1
    direct = (await client.get(url(repo, "dependents?path=pkg/models.py"), headers=headers)).json()
    assert {i["node"]["key"] for i in direct["items"]} == {"pkg/__init__.py", "app/service.py"}

    unresolved = (await client.get(url(repo, "unresolved?path=app/service.py"), headers=headers)).json()
    assert {"missing_fn"} <= {i["target_name"] for i in unresolved["items"]}
    assert unresolved["counts"]["external"] >= 1
    only_external = (await client.get(url(repo, "unresolved?resolution=external"), headers=headers)).json()
    assert {i["resolution"] for i in only_external["items"]} == {"external"}
    assert (await client.get(url(repo, "callers?path=pkg/util.py&qualified_name=nope"),
                             headers=headers)).status_code == 404


async def test_impact_of_a_function(client: AsyncClient, db_session):
    repo, headers = await setup(db_session)
    body = await impact(client, repo, headers, [{"file_path": "pkg/util.py", "qualified_name": "fmt"}])
    items = {i["node"]["key"]: i for i in body["items"]}
    run = items["app/service.py::run"]
    assert run["direct"] and run["depth"] == 1 and run["relationship"] == "CALLS" and not run["possible"]
    assert run["score"] == pytest.approx(1.1)  # resolved call, public symbol
    assert "`run` calls `fmt`" in run["explanation"]
    assert [t["node"]["key"] for t in body["tests"]] == ["tests/test_util.py::test_fmt"]
    assert body["tests"][0]["test_relation"] == "direct"
    assert body["counts"]["direct"] == len([i for i in body["items"] if i["direct"]])
    assert body["files"][0]["key"] == "app/service.py" and body["modules"][0]["key"] == "app"
    assert not body["truncated"] and body["graph_commit_sha"] == C1


async def test_impact_through_inheritance_overrides_and_possible_calls(client: AsyncClient, db_session):
    repo, headers = await setup(db_session)
    body = await impact(client, repo, headers, [{"file_path": "pkg/models.py", "qualified_name": "Base"}])
    items = {i["node"]["key"]: i for i in body["items"]}
    # Base's members are seeds: callers of Base.check (super call, ambiguous call) are reached.
    assert items["pkg/models.py::User"]["relationship"] == "INHERITS"
    assert items["pkg/models.py::User"]["score"] == pytest.approx(1.0)  # 0.9 + public bonus
    assert items["app/service.py::run"]["possible"] or items["app/service.py::run"]["relationship"] == "CALLS"
    assert any(c["key"] == "pkg/models.py::User" for c in body["classes"])

    # Changing an override: callers of the base method may dispatch to it (possible).
    override = await impact(client, repo, headers, [{"file_path": "pkg/models.py", "qualified_name": "User.check"}])
    items = {i["node"]["key"]: i for i in override["items"]}
    assert items["pkg/models.py::Base.save"]["relationship"] == "OVERRIDE" and items["pkg/models.py::Base.save"]["possible"]
    assert "override" in items["pkg/models.py::Base.save"]["explanation"]
    confirmed = await impact(client, repo, headers, [{"file_path": "pkg/models.py", "qualified_name": "User.check"}],
                             include_possible=False)
    assert "pkg/models.py::Base.save" not in {i["node"]["key"] for i in confirmed["items"]}
    assert all(not i["possible"] for i in confirmed["items"])


async def test_impact_depth_decay_cycles_and_files(client: AsyncClient, db_session):
    repo, headers = await setup(db_session)
    body = await impact(client, repo, headers, [{"file_path": "app/a.py", "qualified_name": "f"}], depth=4)
    items = {i["node"]["key"]: i for i in body["items"]}
    assert items["app/b.py::loop"]["depth"] == 1
    assert ["app/a.py", "app/b.py"] in body["cycles"]
    # A whole file: its importers through module imports and symbol imports.
    file_body = await impact(client, repo, headers, [{"file_path": "pkg/util.py"}], depth=2)
    keys = {i["node"]["key"]: i for i in file_body["items"]}
    assert keys["app/service.py::run"]["depth"] == 1
    assert "pkg/__init__.py" in keys and keys["pkg/__init__.py"]["relationship"] == "IMPORTS_MODULE"
    indirect = [i for i in file_body["items"] if i["depth"] == 2]
    assert indirect and all(i["score"] <= 0.6 * 1.0 + 0.1 + 1e-9 for i in indirect)
    assert file_body["limits"]["max_depth"] == 6


async def test_impact_limits_and_validation(client: AsyncClient, db_session, monkeypatch):
    repo, headers = await setup(db_session)
    monkeypatch.setattr(impact_mod, "MAX_NODES", 2)
    body = await impact(client, repo, headers, [{"file_path": "pkg/util.py"}], depth=3)
    assert body["truncated"] and len(body["items"]) + len(body["tests"]) <= 2
    monkeypatch.setattr(impact_mod, "MAX_NODES", 500)
    monkeypatch.setattr(impact_mod, "MAX_EDGES", 1)
    body = await impact(client, repo, headers, [{"file_path": "pkg/util.py"}], depth=3)
    assert body["truncated"] and body["counts"]["edges_examined"] <= 1
    for bad in ({"targets": []}, {"targets": [{"file_path": "a"}], "depth": 7},
                {"targets": [{"file_path": "a"}] * 21}):
        assert (await client.post(url(repo, "impact"), json=bad, headers=headers)).status_code == 422
    missing = await client.post(url(repo, "impact"), json={"targets": [{"file_path": "nope.py"}]}, headers=headers)
    assert missing.status_code == 404


async def test_impact_query_count_is_bounded(client: AsyncClient, db_session):
    """Batched per level: the number of statements does not grow with the number of reached nodes."""
    repo, headers = await setup(db_session)
    engine = db_session.get_bind()
    statements = []

    def count(*args, **kwargs):
        statements.append(1)

    event.listen(engine.sync_engine if hasattr(engine, "sync_engine") else engine, "before_cursor_execute", count)
    try:
        await impact(client, repo, headers, [{"file_path": "pkg/util.py"}], depth=6)
    finally:
        event.remove(engine.sync_engine if hasattr(engine, "sync_engine") else engine, "before_cursor_execute", count)
    assert len(statements) <= 40, len(statements)


async def test_graph_queries_are_rate_limited(client: AsyncClient, db_session, monkeypatch):
    repo, headers = await setup(db_session)
    monkeypatch.setattr(graph_query_rate_limiter, "limit", 2)
    assert (await client.get(url(repo, "overview"), headers=headers)).status_code == 200
    assert (await client.get(url(repo, "search?q=a"), headers=headers)).status_code == 200
    assert (await client.get(url(repo, "overview"), headers=headers)).status_code == 429


async def test_neighborhood_counts_each_relationship_once(client: AsyncClient, db_session):
    """With direction=both an edge is found from both ends at the next level; it is one call."""
    repo, headers = await setup(db_session)
    body = (await client.get(url(repo, "neighborhood?path=pkg/util.py&qualified_name=fmt&direction=both&depth=2"),
                             headers=headers)).json()
    edge = next(e for e in body["edges"] if e["source"] == "app/service.py::run" and e["target"] == "pkg/util.py::fmt")
    assert edge["count"] == 1
    files = (await client.get(url(repo, "neighborhood?path=pkg/util.py&direction=both&depth=2&types=IMPORTS"),
                              headers=headers)).json()
    imports = next(e for e in files["edges"] if e["source"] == "tests/test_util.py" and e["target"] == "pkg/util.py")
    assert imports["count"] == 1
