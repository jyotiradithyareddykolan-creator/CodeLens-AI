"""Fixed-window rate limiting for expensive endpoints (AI chat).

Counts live in Redis so every API process shares them. If Redis is unreachable the
limiter falls back to per-process counting (logged), so a Redis outage degrades the
limit instead of disabling chat. Tests use the in-memory backend.
"""

import logging
import time
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from app.core.config import settings

logger = logging.getLogger(__name__)


@dataclass
class RateLimitResult:
    allowed: bool
    retry_after: int  # seconds until the window resets
    remaining: int


class FixedWindowRateLimiter:
    def __init__(self, name: str, limit: int, window_seconds: int = 60, *, use_redis: Optional[bool] = None):
        self.name = name
        self.limit = limit
        self.window = window_seconds
        self.use_redis = settings.ENVIRONMENT != "testing" if use_redis is None else use_redis
        self._memory: Dict[Tuple[str, int], int] = {}
        self._redis = None

    def reset(self) -> None:
        self._memory.clear()

    def _window(self, now: float) -> Tuple[int, int]:
        index = int(now // self.window)
        return index, int((index + 1) * self.window - now) or 1

    async def _redis_incr(self, key: str) -> int:
        if self._redis is None:
            import redis.asyncio as aioredis

            self._redis = aioredis.from_url(settings.REDIS_URL, socket_timeout=0.5, socket_connect_timeout=0.5)
        pipe = self._redis.pipeline()
        pipe.incr(key)
        pipe.expire(key, self.window + 5)
        count, _ = await pipe.execute()
        return int(count)

    async def hit(self, subject: str) -> RateLimitResult:
        if self.limit <= 0:
            return RateLimitResult(True, 0, 0)
        index, retry_after = self._window(time.time())
        count = None
        if self.use_redis:
            try:
                count = await self._redis_incr(f"codelens:ratelimit:{self.name}:{subject}:{index}")
            except Exception as exc:  # Redis down / misconfigured: degrade to per-process limits
                logger.warning("Rate limiter falling back to memory (%s)", type(exc).__name__)
                self._redis = None
        if count is None:
            for key in [k for k in self._memory if k[1] < index]:
                del self._memory[key]
            count = self._memory.get((subject, index), 0) + 1
            self._memory[(subject, index)] = count
        return RateLimitResult(count <= self.limit, retry_after, max(0, self.limit - count))


chat_rate_limiter = FixedWindowRateLimiter("chat", settings.CHAT_RATE_LIMIT_PER_MINUTE, 60)
# Keyed by user id (never repository id), so switching repositories shares one budget.
search_rate_limiter = FixedWindowRateLimiter("search", settings.SEARCH_RATE_LIMIT_PER_MINUTE, 60)
# Manual PR analyses (each may call Gemini several times) and PR syncs (GitHub API).
pr_analysis_rate_limiter = FixedWindowRateLimiter("pr_analysis", settings.PR_ANALYSIS_RATE_LIMIT_PER_MINUTE, 60)
pr_sync_rate_limiter = FixedWindowRateLimiter("pr_sync", settings.PR_SYNC_RATE_LIMIT_PER_MINUTE, 60)
# Graph rebuilds re-parse the whole repository; graph queries are bounded but not free.
graph_rebuild_rate_limiter = FixedWindowRateLimiter("graph_rebuild", settings.GRAPH_REBUILD_RATE_LIMIT_PER_MINUTE, 60)
graph_query_rate_limiter = FixedWindowRateLimiter("graph_query", settings.GRAPH_QUERY_RATE_LIMIT_PER_MINUTE, 60)
