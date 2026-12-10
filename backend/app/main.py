import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.api import api_router
from app.api.v1.health import health_check, readiness_check
from app.core.config import settings

logger = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup actions
    # The schema is owned by Alembic: run `alembic upgrade head` before starting the API
    # (docker-compose does this automatically). Tables are intentionally not created here.
    logger.info("Starting %s v%s [%s]", settings.PROJECT_NAME, settings.VERSION, settings.ENVIRONMENT)
    yield
    logger.info("Shutting down %s", settings.PROJECT_NAME)


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="Full-Stack AI Codebase Intelligence & Pull Request Analyzer Platform",
    # Interactive docs are a development aid; production does not publish the API surface.
    openapi_url=None if settings.ENVIRONMENT == "production" else f"{settings.API_V1_STR}/openapi.json",
    docs_url=None if settings.ENVIRONMENT == "production" else f"{settings.API_V1_STR}/docs",
    redoc_url=None if settings.ENVIRONMENT == "production" else f"{settings.API_V1_STR}/redoc",
    lifespan=lifespan,
)

@app.middleware("http")
async def unhandled_errors(request: Request, call_next):
    """Last-resort handler: a JSON 500 with no internals (exception text, SQL, URLs, tokens).

    Registered before CORS so CORS stays the outer middleware and browsers can read the
    error instead of reporting a CORS failure.
    """
    try:
        return await call_next(request)
    except Exception as exc:  # noqa: BLE001 - HTTPException and validation errors never reach here
        logger.error("Unhandled %s on %s %s", type(exc).__name__, request.method, request.url.path,
                     exc_info=settings.DEBUG)
        return JSONResponse(status_code=500, content={
            "detail": "Something went wrong on the server. Please try again; if it keeps happening, check the "
                      "server logs."})


# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.BACKEND_CORS_ORIGINS,
    allow_credentials=True,
    # Only what the SPA uses: narrower preflights limit what other origins can attempt.
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
)

# Top-level Kubernetes & Docker health endpoints
app.add_api_route("/health", health_check, methods=["GET"], tags=["Health"])
app.add_api_route("/ready", readiness_check, methods=["GET"], tags=["Health"])

# Mount API routes under /api and /api/v1
app.include_router(api_router, prefix="/api")
app.include_router(api_router, prefix=settings.API_V1_STR)


@app.get("/", tags=["Root"])
def read_root():
    return {
        "app": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "status": "online",
        "docs": f"{settings.API_V1_STR}/docs",
    }
