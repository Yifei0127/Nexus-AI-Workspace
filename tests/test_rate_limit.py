"""
Rate limiting tests.

The limiter is tested at two levels. The counter itself is exercised
directly with an injected clock, because the alternative is a test that
sleeps for a minute to watch a window roll over. The middleware is then
exercised over HTTP to confirm it is actually wired in, which the unit
test cannot show.
"""

import pytest

from backend.api import rate_limit
from backend.api.rate_limit import RateLimiter, Role, _limit_for
from conftest import MEMBER_KEY, VIEWER_KEY, headers

# ---------------------------------------------------------------------------
# The counter
# ---------------------------------------------------------------------------


def test_allows_up_to_the_limit():
    limiter = RateLimiter()
    for _ in range(5):
        allowed, _, _ = limiter.check("caller", limit=5, now=100.0)
        assert allowed


def test_rejects_past_the_limit():
    limiter = RateLimiter()
    for _ in range(5):
        limiter.check("caller", limit=5, now=100.0)

    allowed, remaining, retry_after = limiter.check("caller", limit=5, now=100.0)
    assert allowed is False
    assert remaining == 0
    assert retry_after > 0


def test_remaining_counts_down():
    """A client should be able to slow itself down before being refused."""
    limiter = RateLimiter()
    seen = [limiter.check("caller", limit=3, now=100.0)[1] for _ in range(3)]
    assert seen == [2, 1, 0]


def test_window_resets():
    """Past the window, the allowance comes back."""
    limiter = RateLimiter()
    for _ in range(3):
        limiter.check("caller", limit=3, now=100.0)
    assert limiter.check("caller", limit=3, now=100.0)[0] is False

    allowed, _, _ = limiter.check("caller", limit=3, now=100.0 + rate_limit.WINDOW_SECONDS)
    assert allowed is True


def test_callers_are_counted_separately():
    """One noisy client must not exhaust another's allowance.

    This is why callers are keyed by API key rather than by IP address:
    several clients can share one address behind a proxy.
    """
    limiter = RateLimiter()
    for _ in range(3):
        limiter.check("noisy", limit=3, now=100.0)

    assert limiter.check("noisy", limit=3, now=100.0)[0] is False
    assert limiter.check("quiet", limit=3, now=100.0)[0] is True


def test_limits_differ_by_role(monkeypatch):
    """Each role's allowance is configurable, with a sane default."""
    monkeypatch.delenv("NEXUS_RATE_LIMIT_MEMBER", raising=False)
    assert _limit_for(Role.MEMBER) == rate_limit.DEFAULT_LIMITS[Role.MEMBER]

    monkeypatch.setenv("NEXUS_RATE_LIMIT_MEMBER", "7")
    assert _limit_for(Role.MEMBER) == 7


def test_nonsense_limit_falls_back_to_the_default(monkeypatch):
    """A typo in configuration must not switch the limiter off."""
    monkeypatch.setenv("NEXUS_RATE_LIMIT_VIEWER", "not-a-number")
    assert _limit_for(Role.VIEWER) == rate_limit.DEFAULT_LIMITS[Role.VIEWER]

    monkeypatch.setenv("NEXUS_RATE_LIMIT_VIEWER", "0")
    assert _limit_for(Role.VIEWER) == rate_limit.DEFAULT_LIMITS[Role.VIEWER]


# ---------------------------------------------------------------------------
# The middleware
# ---------------------------------------------------------------------------


def test_limit_headers_are_returned(client):
    """So a client can pace itself rather than discover the limit by refusal."""
    response = client.get("/api/items", headers=headers(MEMBER_KEY))
    assert response.headers["x-ratelimit-limit"]
    assert int(response.headers["x-ratelimit-remaining"]) >= 0


def test_a_flood_is_refused_with_429(client, monkeypatch):
    """End to end: past the allowance, the API answers 429 with Retry-After."""
    monkeypatch.setenv("NEXUS_RATE_LIMIT_VIEWER", "4")
    rate_limit.limiter.reset()

    codes = [
        client.get("/api/items", headers=headers(VIEWER_KEY)).status_code
        for _ in range(6)
    ]

    assert codes[:4] == [200, 200, 200, 200]
    assert codes[4] == 429

    refused = client.get("/api/items", headers=headers(VIEWER_KEY))
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) > 0
    # Hardening headers are on the refusal too, not only on success.
    assert refused.headers["x-content-type-options"] == "nosniff"


def test_health_is_never_throttled(client, monkeypatch):
    """Throttling the liveness check turns a load spike into a false alarm."""
    monkeypatch.setenv("NEXUS_RATE_LIMIT_VIEWER", "2")
    rate_limit.limiter.reset()

    for _ in range(20):
        assert client.get("/api/health").status_code == 200
