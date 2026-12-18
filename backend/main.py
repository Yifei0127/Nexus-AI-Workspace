"""
Nexus — API boundary (Contract A).

The interface between the presentation tier in the browser and the
application tier on the server. Deliberately thin: each route validates
its input, calls one function in the tier below, and returns the result.
No business rules and no SQL appear here.

Version 5 added authentication, request logging and a replace-in-full PUT
alongside the partial-update PATCH.

Version 10 adds the enterprise concerns:

  * Role-based access control. Each route states the minimum role that may
    call it, next to the route itself, so what a role may do is readable
    from this file rather than assembled from a permissions table
    elsewhere. Read is viewer, write is member, destructive and
    administrative operations are admin.

  * Tenant isolation. The user whose rows a request sees comes from the
    presented key, not from a fixed local account. Two keys issued to
    different people cannot read each other's items.

  * Rate limiting, security response headers, and an audit trail of
    refusals and writes.

Run from the project root:
    uvicorn backend.main:app --reload
"""

import logging
import time
from contextlib import asynccontextmanager
from datetime import date
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .api import security
from .api.headers import SecurityHeadersMiddleware
from .api.logging_middleware import RequestLoggingMiddleware, configure_logging
from .api.rate_limit import RateLimitMiddleware
from .api.security import Principal, Role, require_role
from .data_access import crypto, gateway
from .data_access.repositories import (
    audit,
    cache,
    history,
    preferences,
    users,
    work_items,
)
from .db import adapter
from .services import ai_client, assistant, sync
from .services.registry import registry

logger = logging.getLogger("nexus.api")

VERSION = "10.0.0"

STARTED_AT = time.time()

@asynccontextmanager
async def lifespan(_: FastAPI):
    """Startup work: configure logging, create the schema, purge the cache.

    A lifespan handler rather than the @app.on_event("startup") decorator
    Version 5 used. on_event is deprecated in current FastAPI and prints a
    warning on every run; the replacement is a context manager where
    everything before `yield` is startup and everything after is shutdown.
    """
    configure_logging()
    adapter.initialise()
    removed = cache.purge_expired()
    logger.info(
        "Nexus API %s ready — database=%s, plugins=%d, auth=%s, keys=%d, "
        "token encryption=%s, cache entries purged=%d",
        VERSION,
        adapter.backend_name(),
        len(registry.all_plugins()),
        "enabled" if security.AUTH_ENABLED else "DISABLED",
        len(security.PRINCIPALS),
        "on" if crypto.is_enabled() else "OFF",
        removed,
    )
    yield
    logger.info("Nexus API shutting down")


app = FastAPI(
    title="Nexus API",
    version=VERSION,
    lifespan=lifespan,
    description=(
        "Unified AI workspace assistant.\n\n"
        "All endpoints except `/api/health` require an API key in the "
        "`X-API-Key` header when `NEXUS_API_KEYS` is configured. Each key "
        "carries a role — admin, member or viewer — and the rows a request "
        "sees are those of the user the key was issued to."
    ),
)

# Middleware order matters, and reads bottom-up: the last one added is the
# outermost, so it sees the request first and the response last.
#
#   logging         innermost — times the handler itself
#   rate limit      refuses a flood before the body is parsed
#   security head.  outermost — so its headers reach every response
#
# The security headers must be outermost. Placing the rate limiter outside
# them was the first arrangement tried, and it was wrong: a 429 is returned
# by the limiter itself and never reaches an inner middleware, so refusals
# went out without the hardening headers that every other response carried.
# `test_a_flood_is_refused_with_429` asserts the headers are on the refusal,
# which is what found it.
app.add_middleware(RequestLoggingMiddleware)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)

# The front end is opened as a local file during development, which the
# browser treats as a null origin. Acceptable for a local prototype; would
# be restricted to known hosts before deployment. Note that a permissive
# CORS policy is not a way past authentication — the browser still has to
# send a valid X-API-Key, which a hostile page does not have.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "X-RateLimit-Limit", "X-RateLimit-Remaining"],
)

# Named dependencies, so each route below reads as a statement of who may
# call it. Defining them once means a new route is written with a role
# rather than with a list of checks.
viewer = Depends(require_role(Role.VIEWER))
member = Depends(require_role(Role.MEMBER))
admin = Depends(require_role(Role.ADMIN))


def _user_id(principal: Principal) -> int:
    """Resolve the caller to a user id, creating the row on first sight.

    This one function is the whole of tenant isolation at this tier. Every
    repository query below already filters on user_id; what changed in
    Version 10 is that the id varies by caller instead of always being the
    local user.
    """
    user = users.ensure(principal.email, role=principal.role.value)
    return int(user["id"])


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------
@app.get("/api/health", tags=["status"])
def health() -> dict[str, Any]:
    """Liveness check. Deliberately public so monitoring needs no key.

    Reports whether each protection is switched on, because a service
    running with authentication or encryption disabled should be visible
    from outside rather than only in a startup log nobody reads.
    """
    return {
        "status": "ok",
        "version": VERSION,
        "database": adapter.backend_name(),
        "plugins": len(registry.all_plugins()),
        "auth": "enabled" if security.AUTH_ENABLED else "disabled",
        "token_encryption": "enabled" if crypto.is_enabled() else "disabled",
        "ai_model": "configured" if ai_client.is_configured() else "rule-based fallback",
    }


@app.get("/api/metrics", tags=["status"])
def metrics(principal: Principal = viewer) -> dict[str, Any]:
    """Operational counters, for a monitoring dashboard.

    Plain JSON rather than the Prometheus text format. Prometheus is what
    this would expose in production, but adding the client library to read
    four numbers would be more dependency than the numbers are worth; the
    shape is close enough that swapping it is a small change.

    Authenticated, because counts of a tenant's items are that tenant's
    information. Exempt from the rate limiter, because throttling the
    endpoint that reports whether the service is healthy turns a load
    spike into a false outage alarm.
    """
    user_id = _user_id(principal)
    return {
        "uptime_seconds": round(time.time() - STARTED_AT, 1),
        "version": VERSION,
        "database": adapter.backend_name(),
        "registered_plugins": len(registry.all_plugins()),
        "open_items": sum(work_items.counts_by_source(user_id).values()),
        "queries_logged": len(history.recent(limit=100)),
        "audit_denials": audit.count_denied(),
        "cache_entries_live": cache.live_count(),
    }


@app.get("/api/plugins", tags=["status"])
def list_plugins(principal: Principal = viewer) -> list[dict[str, Any]]:
    """Registered plugins with open item counts, for the settings screen."""
    counts = work_items.counts_by_source(_user_id(principal))
    return [
        {
            "name": plugin.name,
            "display_name": plugin.display_name,
            "kind": plugin.kind.value,
            "requires_auth": plugin.requires_auth,
            "connected": gateway.is_authorised(plugin) and plugin.is_connected,
            "open_items": counts.get(plugin.name, 0),
        }
        for plugin in registry.all_plugins()
    ]


@app.get("/api/me", tags=["status"])
def me(principal: Principal = viewer) -> dict[str, Any]:
    """The calling user, with the role their key carries."""
    user = users.ensure(principal.email, role=principal.role.value)
    return {
        "id": user["id"],
        "email": user["email"],
        "display_name": user["display_name"],
        "role": principal.role.value,
    }


# ---------------------------------------------------------------------------
# Work items — CRUD
# ---------------------------------------------------------------------------
class ItemCreate(BaseModel):
    """Body for POST and PUT. Every field the caller controls."""

    title: str = Field(min_length=1, max_length=300, examples=["Draft the sprint summary"])
    due_at: str | None = Field(default=None, examples=["2026-10-24T17:00:00"])
    priority: str = Field(default="medium", pattern="^(high|medium|low)$")
    notes: str | None = Field(default=None, max_length=2000)
    url: str | None = None


class ItemUpdate(BaseModel):
    """Body for PATCH. Every field optional; omitted fields are untouched."""

    title: str | None = Field(default=None, min_length=1, max_length=300)
    due_at: str | None = None
    priority: str | None = Field(default=None, pattern="^(high|medium|low)$")
    status: str | None = Field(default=None, pattern="^(open|done|archived)$")
    notes: str | None = Field(default=None, max_length=2000)
    url: str | None = None


@app.get("/api/items", tags=["items"])
def read_items(
    principal: Principal = viewer,
    start: str | None = Query(default=None, description="ISO date; items due on or after"),
    end: str | None = Query(default=None, description="ISO date; items due on or before"),
    status_filter: str = Query(
        default="open", alias="status", pattern="^(open|done|archived|all)$"
    ),
    source: str | None = Query(default=None, description="Restrict to one service"),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    """List items, filtered by date window, status and service.

    Scoped to the calling user. There is no parameter for whose items to
    read, which is the point: a route that accepted a user id would make
    isolation a thing the caller is trusted with.
    """
    return work_items.list_items(
        user_id=_user_id(principal), start=start, end=end,
        status=status_filter, source=source, limit=limit,
    )


@app.get("/api/items/{item_id}", tags=["items"])
def read_item(item_id: int, principal: Principal = viewer) -> dict[str, Any]:
    """One item.

    Another tenant's item id returns 404, not 403. 403 would confirm that
    the id exists, which turns this route into a way of enumerating how
    much other people have.
    """
    item = work_items.get(_user_id(principal), item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    return item


@app.post("/api/items", status_code=201, tags=["items"])
def create_item(payload: ItemCreate, principal: Principal = member) -> dict[str, Any]:
    """Create an item owned by the user rather than synced from a service."""
    try:
        item = work_items.create(
            user_id=_user_id(principal),
            title=payload.title,
            due_at=payload.due_at,
            priority=payload.priority,
            notes=payload.notes,
            url=payload.url,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    logger.info("Created item %s", item.get("id"))
    audit.record(
        action="item.create", outcome="allowed",
        actor_email=principal.email, actor_role=principal.role.value,
        target=f"item:{item.get('id')}",
    )
    return item


@app.put("/api/items/{item_id}", tags=["items"])
def replace_item(
    item_id: int, payload: ItemCreate, principal: Principal = member
) -> dict[str, Any]:
    """Replace an item in full.

    PUT and PATCH differ deliberately. PUT takes a complete representation
    and resets anything the body omits to its default — a note left out is
    cleared. PATCH changes only the fields supplied. A client that holds a
    whole item and wants to store it wants PUT; a client toggling one
    field wants PATCH.
    """
    user_id = _user_id(principal)
    if work_items.get(user_id, item_id) is None:
        raise HTTPException(status_code=404, detail="Item not found")

    try:
        item = work_items.update(
            user_id, item_id,
            title=payload.title,
            due_at=payload.due_at,
            priority=payload.priority,
            notes=payload.notes,
            url=payload.url,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    audit.record(
        action="item.replace", outcome="allowed",
        actor_email=principal.email, actor_role=principal.role.value,
        target=f"item:{item_id}",
    )
    return item


@app.patch("/api/items/{item_id}", tags=["items"])
def update_item(
    item_id: int, payload: ItemUpdate, principal: Principal = member
) -> dict[str, Any]:
    """Update whichever fields were supplied. Omitted fields are untouched."""
    try:
        item = work_items.update(
            _user_id(principal), item_id, **payload.model_dump(exclude_unset=True)
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if item is None:
        raise HTTPException(status_code=404, detail="Item not found")

    audit.record(
        action="item.update", outcome="allowed",
        actor_email=principal.email, actor_role=principal.role.value,
        target=f"item:{item_id}",
    )
    return item


@app.delete(
    "/api/items/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["items"],
)
def delete_item(item_id: int, principal: Principal = admin) -> None:
    """Delete an item permanently.

    Admin only, while every other item operation is member. Deletion is
    the one action here that cannot be undone — an item marked done is
    recoverable, a deleted row is not — so it is held at a higher role
    than the work people do every day.
    """
    if not work_items.delete(_user_id(principal), item_id):
        raise HTTPException(status_code=404, detail="Item not found")

    logger.info("Deleted item %s", item_id)
    audit.record(
        action="item.delete", outcome="allowed",
        actor_email=principal.email, actor_role=principal.role.value,
        target=f"item:{item_id}",
    )


# ---------------------------------------------------------------------------
# Sync and ask
# ---------------------------------------------------------------------------
class SyncRequest(BaseModel):
    start: date
    end: date


@app.post("/api/sync", tags=["integration"])
def run_sync(request: SyncRequest, principal: Principal = member) -> dict[str, Any]:
    """Pull every connected service into the database for a date window."""
    if request.end < request.start:
        raise HTTPException(status_code=422, detail="end must not precede start")

    report = sync.sync_all(request.start, request.end, _user_id(principal))
    if report.failed:
        logger.warning("Sync completed with failures: %s", report.failed)

    audit.record(
        action="sync.run", outcome="allowed",
        actor_email=principal.email, actor_role=principal.role.value,
        detail=f"{request.start}..{request.end}",
    )
    return report.to_dict()


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500, examples=["What is due this week?"])
    today: date | None = Field(default=None, description="Reference date, for demonstrations")
    sync: bool = Field(default=True, description="Refresh from services before answering")


@app.post("/api/ask", tags=["assistant"])
def ask(request: AskRequest, principal: Principal = member) -> dict[str, Any]:
    """Answer one natural-language question from stored items.

    Member rather than viewer, even though it reads. A question can
    trigger a sync and a language-model call, so it spends a shared quota;
    a read-only key should not be able to spend it.
    """
    try:
        result = assistant.answer(request.question, today=request.today, do_sync=request.sync)
    except Exception as error:  # noqa: BLE001
        logger.exception("Assistant failed")
        raise HTTPException(status_code=500, detail=f"Assistant failed: {error}") from error
    return result.to_dict()


@app.get("/api/history", tags=["assistant"])
def read_history(
    principal: Principal = viewer,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict[str, Any]]:
    """Recent questions, which backs the agent trace view."""
    return history.recent(limit=limit)


# ---------------------------------------------------------------------------
# Preferences and cache
# ---------------------------------------------------------------------------
@app.get("/api/preferences", tags=["settings"])
def read_preferences(principal: Principal = viewer) -> dict[str, str]:
    return preferences.all_values()


class PreferenceUpdate(BaseModel):
    key: str = Field(min_length=1, max_length=50)
    value: str = Field(max_length=200)


@app.post("/api/preferences", tags=["settings"])
def write_preference(
    update: PreferenceUpdate, principal: Principal = member
) -> dict[str, str]:
    preferences.set_value(update.key, update.value)
    return preferences.all_values()


@app.post("/api/cache/clear", tags=["settings"])
def clear_cache(principal: Principal = admin) -> dict[str, str]:
    """Empty the response cache.

    Admin, because the cache is shared: clearing it sends every subsequent
    request back to the external services, which is a cost one caller
    should not be able to impose on everyone.
    """
    cache.clear()
    logger.info("Response cache cleared")
    audit.record(
        action="cache.clear", outcome="allowed",
        actor_email=principal.email, actor_role=principal.role.value,
    )
    return {"status": "cleared"}


# ---------------------------------------------------------------------------
# Administration
# ---------------------------------------------------------------------------
@app.get("/api/audit", tags=["admin"])
def read_audit(
    principal: Principal = admin,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict[str, Any]]:
    """The security audit trail: refusals and writes, most recent first."""
    return audit.recent(limit=limit)


@app.get("/api/users", tags=["admin"])
def read_users(principal: Principal = admin) -> list[dict[str, Any]]:
    """Every user with their recorded role, for an access review."""
    return users.all_users()
