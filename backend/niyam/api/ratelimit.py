"""Per-client token-bucket rate limiting. In-memory by default; anything with `check()` can replace it."""

from __future__ import annotations

import time
from typing import Protocol

from fastapi import HTTPException, Request


class RateLimiter(Protocol):
    def check(self, key: str) -> tuple[bool, float]:
        """(allowed, seconds until the next request would be allowed)."""


class TokenBucketLimiter:
    """`per_minute` requests per key per minute, with bursts up to `burst` (default: per_minute)."""

    def __init__(self, per_minute: int, burst: int | None = None, max_keys: int = 10_000) -> None:
        self.rate = max(per_minute, 1) / 60.0
        self.capacity = float(burst if burst is not None else max(per_minute, 1))
        self.max_keys = max_keys
        self._buckets: dict[str, tuple[float, float]] = {}  # key -> (tokens, last_seen)

    def check(self, key: str, now: float | None = None) -> tuple[bool, float]:
        now = time.monotonic() if now is None else now
        tokens, last = self._buckets.get(key, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - last) * self.rate)
        if tokens >= 1.0:
            self._buckets[key] = (tokens - 1.0, now)
            allowed, retry_after = True, 0.0
        else:
            self._buckets[key] = (tokens, now)
            allowed, retry_after = False, (1.0 - tokens) / self.rate
        if len(self._buckets) > self.max_keys:
            self._prune(now)
        return allowed, retry_after

    def _prune(self, now: float) -> None:
        full_after = self.capacity / self.rate  # a bucket idle this long is full again: forget it
        for key in [k for k, (_, last) in self._buckets.items() if now - last > full_after]:
            del self._buckets[key]


def client_key(request: Request) -> str:
    """The connecting address. Behind a reverse proxy run uvicorn with --proxy-headers and
    --forwarded-allow-ips so this is the real client. It is used only as an in-memory bucket key."""
    return request.client.host if request.client else "unknown"


async def rate_limit(request: Request) -> None:
    limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
    if limiter is None:
        return
    allowed, retry_after = limiter.check(client_key(request))
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Try again shortly.",
            headers={"Retry-After": str(max(1, int(retry_after + 0.999)))},
        )
