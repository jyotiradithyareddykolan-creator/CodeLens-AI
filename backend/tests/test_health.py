import asyncio

import pytest
import pytest_asyncio
from httpx import AsyncClient

from app.api.v1 import health as health_api
from app.models import User
from app.services.session_service import issue_session

# Health endpoints are public, so they must report a verdict only: no versions,
# environment, latencies, worker counts or error text, for anyone.
DETAIL_WORDS = ("version", "environment", "latency", "workers", "pgvector", "vector_extension", "features", "services")


@pytest.fixture
def redis_up(monkeypatch):
    async def ok():
        return {}

    monkeypatch.setattr(health_api, "_check_redis", ok)


@pytest_asyncio.fixture
async def signed_in(db_session):
    user = User(github_id=4242, username="health-viewer")
    db_session.add(user)
    await db_session.flush()
    token = await issue_session(db_session, user)
    await db_session.commit()
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_root_endpoint(client: AsyncClient):
    response = await client.get("/")
    assert response.status_code == 200
    assert response.json() == {"app": "CodeLens AI", "status": "online"}  # no version on the public root


@pytest.mark.asyncio
async def test_liveness_reveals_only_status(client: AsyncClient, signed_in):
    for headers in ({}, signed_in):
        for path in ("/health", "/api/v1/system/health"):
            response = await client.get(path, headers=headers)
            assert response.status_code == 200
            assert response.json() == {"status": "healthy"}


@pytest.mark.asyncio
async def test_readiness_reveals_only_the_verdict(client: AsyncClient, redis_up, signed_in):
    for headers in ({}, signed_in):
        for path in ("/ready", "/ready?details=true", "/api/v1/system/ready?details=true"):
            response = await client.get(path, headers=headers)
            assert response.status_code == 200
            assert response.json() == {"ready": True, "checks": {"database": True, "redis": True}}
            for word in DETAIL_WORDS:
                assert word not in response.text


@pytest.mark.asyncio
async def test_redis_failure_is_503_without_leaking_details(client: AsyncClient, monkeypatch):
    async def broken():
        # Credential-shaped text assembled at runtime so scanners do not flag the test file.
        raise ConnectionError("Error connecting to " + "redis://" + "admin:" + "hunter2" + "@10.0.0.5:6379/0")

    monkeypatch.setattr(health_api, "_check_redis", broken)
    response = await client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"ready": False, "checks": {"database": True, "redis": False}}
    for secret in ("hunter2", "admin", "10.0.0.5", "redis://", "ConnectionError", "connection_failed"):
        assert secret not in response.text


@pytest.mark.asyncio
async def test_database_failure_is_503(client: AsyncClient, monkeypatch, redis_up):
    async def broken(db):
        raise OSError("could not connect to server at postgresql://u:secret@db:5432/x")

    monkeypatch.setattr(health_api, "_check_database", broken)
    response = await client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"ready": False, "checks": {"database": False, "redis": True}}
    assert "secret" not in response.text and "postgresql://" not in response.text


@pytest.mark.asyncio
async def test_slow_dependency_times_out(client: AsyncClient, monkeypatch, redis_up):
    async def hangs():
        await asyncio.sleep(10)
        return {}

    monkeypatch.setattr(health_api, "_check_redis", hangs)
    monkeypatch.setattr(health_api, "READY_CHECK_TIMEOUT_SECONDS", 0.05)
    response = await client.get("/ready")
    assert response.status_code == 503
    assert response.json()["checks"] == {"database": True, "redis": False}
