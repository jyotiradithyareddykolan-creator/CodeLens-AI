import asyncio
import logging
import time
from typing import Any, Awaitable, Callable, Dict

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.session import get_async_db
from app.schemas.health import HealthResponse, ReadyResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["System & Health"])


# These endpoints are public (uptime monitors, load balancers, deploy.sh) and therefore
# report only a verdict: no versions, environment, latencies or worker counts. Operators
# inspect the services on the server itself (container status and logs).


@router.get("/health", response_model=HealthResponse, summary="Liveness Probe")
async def health_check():
    """Liveness probe: returns 200 if the API process is alive and responding."""
    return HealthResponse(status="healthy")


# ---------------------------------------------------------------------------- readiness

READY_CHECK_TIMEOUT_SECONDS = 3.0


async def _timed(check: Callable[[], Awaitable[Dict[str, Any]]], timeout: float) -> Dict[str, Any]:
    """Run one dependency check. Never returns exception text, URLs or credentials."""
    started = time.perf_counter()
    try:
        details = await asyncio.wait_for(check(), timeout=timeout)
    except asyncio.TimeoutError:
        return {"status": "unavailable", "reason": "timeout"}
    except Exception as exc:  # connection refused, auth failure, DNS, driver errors, ...
        logger.warning("Readiness check failed: %s", type(exc).__name__)
        return {"status": "unavailable", "reason": "connection_failed"}
    return {"status": "ok", "latency_ms": round((time.perf_counter() - started) * 1000, 1), **details}


async def _check_database(db: AsyncSession) -> Dict[str, Any]:
    if (await db.execute(text("SELECT 1"))).scalar() != 1:
        raise RuntimeError("unexpected result")
    engine = db.get_bind().dialect.name
    details: Dict[str, Any] = {"engine": engine, "vector_extension": None}
    if engine == "postgresql":
        details["vector_extension"] = (await db.execute(
            text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        )).scalar()
    return details


async def _check_redis() -> Dict[str, Any]:
    client = aioredis.from_url(settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
    try:
        if not await client.ping():
            raise RuntimeError("no pong")
    finally:
        await client.aclose()
    return {}


@router.get("/ready", response_model=ReadyResponse, summary="Readiness Probe")
async def readiness_check(db: AsyncSession = Depends(get_async_db)):
    """Readiness probe: real PostgreSQL and Redis connectivity, each with a timeout.

    Returns 200 with ``ready: true`` when both answer, otherwise 503. Failures are logged
    on the server by type only; the response never carries details.
    """
    database, redis_status = await asyncio.gather(
        _timed(lambda: _check_database(db), READY_CHECK_TIMEOUT_SECONDS),
        _timed(_check_redis, READY_CHECK_TIMEOUT_SECONDS),
    )
    checks = {"database": database["status"] == "ok", "redis": redis_status["status"] == "ok"}
    is_ready = all(checks.values())
    if not is_ready:
        logger.warning("Not ready: database=%s redis=%s", database.get("reason", "ok"), redis_status.get("reason", "ok"))
    return JSONResponse(
        status_code=status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"ready": is_ready, "checks": checks},
    )
