from datetime import datetime
from typing import Any, Dict, Optional
from pydantic import BaseModel, Field


class ServiceHealth(BaseModel):
    status: str = Field(..., description="Service status: healthy, degraded, or unhealthy")
    details: Optional[str] = Field(None, description="Diagnostic details or latency information")


class HealthResponse(BaseModel):
    status: str = Field("healthy", description="Overall platform status")
    # The fields below are returned to signed-in users only.
    app: Optional[str] = Field(None, description="Application name")
    version: Optional[str] = Field(None, description="Current release version")
    timestamp: Optional[datetime] = Field(None, description="UTC check timestamp")
    environment: Optional[str] = Field(None, description="Environment mode")
    services: Optional[Dict[str, ServiceHealth]] = Field(None, description="Status of connected backing services")


class ReadyResponse(BaseModel):
    ready: bool = Field(..., description="Readiness state for accepting user traffic")
    checks: Dict[str, bool] = Field(default_factory=dict, description="Readiness checks per dependency")
    # services and features are returned to signed-in users only.
    services: Dict[str, Dict[str, Any]] = Field(
        default_factory=dict,
        description="Per-dependency status: 'ok' with latency_ms, or 'unavailable' with a reason "
                    "(timeout, connection_failed, no_workers, broker_unavailable). Never contains URLs or errors.",
    )
    features: Dict[str, Dict[str, str]] = Field(
        default_factory=dict, description="Implemented vs planned capabilities (static, not health)",
    )
