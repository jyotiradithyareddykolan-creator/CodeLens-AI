from typing import Dict

from pydantic import BaseModel, Field

# Health endpoints are public, so they report a verdict only: no versions, latencies,
# worker counts or error details.


class HealthResponse(BaseModel):
    status: str = Field("healthy", description="Liveness: 'healthy' while the API process responds")


class ReadyResponse(BaseModel):
    ready: bool = Field(..., description="Readiness state for accepting user traffic")
    checks: Dict[str, bool] = Field(default_factory=dict, description="Readiness per dependency (database, redis)")
