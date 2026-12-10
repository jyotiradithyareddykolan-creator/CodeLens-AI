from fastapi import APIRouter
from app.api.v1.auth import router as auth_router
from app.api.v1.chat import conversation_router, repository_router as chat_repository_router
from app.api.v1.github import router as github_router
from app.api.v1.graph import router as graph_router
from app.api.v1.health import router as health_router
from app.api.v1.indexing import router as indexing_router
from app.api.v1.pull_requests import (
    analysis_router as pr_analysis_router,
    pull_request_router,
    repository_router as pr_repository_router,
)
from app.api.v1.repositories import router as repositories_router
from app.api.v1.webhooks import router as webhooks_router

api_router = APIRouter()

# Mount API V1 routers
api_router.include_router(health_router, prefix="/system", tags=["System"])
api_router.include_router(auth_router)
api_router.include_router(github_router)
api_router.include_router(webhooks_router)
api_router.include_router(repositories_router)
api_router.include_router(indexing_router)
api_router.include_router(graph_router)
api_router.include_router(chat_repository_router)
api_router.include_router(conversation_router)
api_router.include_router(pr_repository_router)
api_router.include_router(pull_request_router)
api_router.include_router(pr_analysis_router)
