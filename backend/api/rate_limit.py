"""
API boundary — per-caller rate limiting.

Why this exists. Every question asked of Nexus can fan out into calls to
several external services and, when the language model is configured, one
paid model call. A client in a retry loop therefore does not just load this
server: it burns a shared third-party quota that the whole team depends on.
A limit at the boundary is the cheapest place to stop that, because the
request is rejected before any plugin or model call is made.

The algorithm is a fixed window: count requests per caller per sixty-second
period and reject once the allowance is spent. A sliding window would be
fairer — a fixed window allows a burst of up to twice the limit across a
boundary — but it needs a timestamp list per caller, and at this scale the
simpler structure is easier to reason about and to demonstrate. The choice
is recorded here rather than left to be rediscovered.

Callers are identified by API key, not by IP address. Several clients can
share one address behind a proxy, and throttling by address would let one
noisy client exhaust the allowance of the others.

Limits are per role, set from the environment:

    NEXUS_RATE_LIMIT_ADMIN=240
    NEXUS_RATE_LIMIT_MEMBER=120
    NEXUS_RATE_LIMIT_VIEWER=60

State is in memory, which is a deliberate limitation rather than an
oversight: it means the limit is per process, so running two backend
instances behind a load balancer doubles the effective allowance. Moving
the counters to Redis is the fix, and is the one piece of this that would
need to change before horizontal scaling is real. It is listed in the
scalability section of the documentation for that reason.
"""

import logging
import os
import threading
import time
from dataclasses import dataclass, field

from fastapi import Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

# Imported as a module, not by name: `security.reload_principals` rebinds
# PRINCIPALS, and a `from … import PRINCIPALS` here would keep pointing at
# the dictionary that existed when this module was first imported.
from . import security
from .security import Role

logger = logging.getLogger("nexus.ratelimit")

WINDOW_SECONDS = 60

DEFAULT_LIMITS = {Role.ADMIN: 240, Role.MEMBER: 120, Role.VIEWER: 60}

# Paths that are never counted. The health endpoint is polled by monitoring
# on a schedule, and rate-limiting the thing that reports whether the
# service is alive would turn a load spike into a false outage alarm.
EXEMPT_PATHS = {"/api/health", "/api/metrics", "/docs", "/openapi.json", "/redoc"}


def _limit_for(role: Role) -> int:
    """Requests per window for a role, overridable from the environment."""
    variable = f"NEXUS_RATE_LIMIT_{role.value.upper()}"
    raw = os.environ.get(variable)
    if raw is None:
        return DEFAULT_LIMITS[role]
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s is not a number; using the default", variable)
        return DEFAULT_LIMITS[role]
    return value if value > 0 else DEFAULT_LIMITS[role]


@dataclass
class _Window:
    """One caller's count within the current window."""

    started_at: float
    count: int = 0


@dataclass
class RateLimiter:
    """Fixed-window counters, keyed by API key.

    A lock guards the dictionary because uvicorn serves requests
    concurrently and two requests from the same caller can otherwise read
    the same count before either writes it back, letting a caller exceed
    the limit under exactly the load the limit exists for.
    """

    windows: dict[str, _Window] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def check(self, caller: str, limit: int, now: float | None = None) -> tuple[bool, int, int]:
        """Record one request.

        Args:
            caller: Identifier to count against, normally the API key.
            limit:  Requests allowed in a window.
            now:    Injectable clock, so the tests can cross a window
                    boundary without sleeping for a minute.

        Returns:
            (allowed, remaining, retry_after_seconds)
        """
        now = time.monotonic() if now is None else now

        with self.lock:
            window = self.windows.get(caller)
            if window is None or now - window.started_at >= WINDOW_SECONDS:
                window = _Window(started_at=now)
                self.windows[caller] = window

            elapsed = now - window.started_at
            retry_after = max(1, int(WINDOW_SECONDS - elapsed) + 1)

            if window.count >= limit:
                return False, 0, retry_after

            window.count += 1
            return True, max(0, limit - window.count), retry_after

    def reset(self) -> None:
        """Drop all counters. Used between tests."""
        with self.lock:
            self.windows.clear()


limiter = RateLimiter()


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Rejects a caller who has spent their allowance for this window.

    Implemented as middleware rather than a route dependency so that it
    runs before FastAPI parses and validates the request body. A client
    flooding the server with large malformed payloads should be stopped
    before that work is done, not after.

    Every response carries X-RateLimit-Limit and X-RateLimit-Remaining so a
    well-behaved client can slow itself down rather than discovering the
    limit by being refused.
    """

    async def dispatch(self, request: Request, call_next):
        if not security.AUTH_ENABLED or request.url.path in EXEMPT_PATHS:
            return await call_next(request)

        presented = request.headers.get("X-API-Key")
        principal = security.PRINCIPALS.get(presented) if presented else None

        # An unknown or missing key is not counted here. Authentication has
        # not run yet, and counting against an attacker-supplied string
        # would let anyone fill this dictionary with junk. The auth
        # dependency rejects the request a moment later.
        if principal is None:
            return await call_next(request)

        limit = _limit_for(principal.role)
        allowed, remaining, retry_after = limiter.check(principal.key, limit)

        if not allowed:
            logger.warning(
                "Rate limit exceeded for a %s key on %s",
                principal.role.value,
                request.url.path,
            )
            # A JSONResponse rather than HTTPException: an exception raised
            # inside middleware is outside the handler that turns one into
            # a response, and would surface to the client as a 500.
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={
                    "detail": f"Rate limit of {limit} requests per minute exceeded"
                },
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                },
            )

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        return response
