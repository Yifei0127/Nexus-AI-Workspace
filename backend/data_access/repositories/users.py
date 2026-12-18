"""
Data access tier — users repository.

Versions 4 to 9 operated as one local user: `current_user()` looked up a
fixed email, and every request resolved to the same row. Version 10 adds
tenant isolation, so this module resolves the user from the authenticated
caller instead.

The isolation itself is not implemented here. It is already in the schema
and the queries: every row in work_items, oauth_tokens and query_history
carries a user_id, and every repository query filters on it. What was
missing was a user_id that varied by caller. Supplying one is all it takes
to turn a single-user prototype into a multi-tenant one, which is the
argument the tiered design was making from Version 3 — the boundary was
drawn in the right place, so the change lands in one function rather than
in every query.

A user row is created on first sight of a key rather than seeded by hand.
Keys are issued by whoever sets NEXUS_API_KEYS, and requiring a separate
registration step before a newly issued key worked would be a trap that
only shows up at the first request.
"""

from typing import Any

from ...db import adapter
from ...db.adapter import DEFAULT_USER_EMAIL


def current_user() -> dict[str, Any] | None:
    """Return the default local user.

    Kept for the unauthenticated path and for the demonstration script.
    """
    return by_email(DEFAULT_USER_EMAIL)


def current_user_id() -> int | None:
    user = current_user()
    return user["id"] if user else None


def by_email(email: str) -> dict[str, Any] | None:
    """Look up one user, or None."""
    return adapter.query_one(
        "SELECT id, email, display_name, role FROM users WHERE email = ?",
        (email,),
    )


def ensure(email: str, display_name: str | None = None, role: str = "member") -> dict[str, Any]:
    """Return the user with this email, creating the row if it is absent.

    The role recorded on the row is the role the key carried when the user
    was first seen. It is informational: authorisation is decided from the
    presented key on every request, not from this column, so changing a
    key's role in the environment takes effect immediately rather than
    requiring the stored row to be updated too. The column exists so that
    the database can answer "who has access and at what level" without the
    environment being available, which is what an access review needs.
    """
    from datetime import datetime, timezone

    existing = by_email(email)
    if existing is not None:
        return existing

    adapter.execute(
        """
        INSERT INTO users (email, display_name, role, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (email) DO NOTHING
        """,
        (
            email,
            display_name or email.split("@")[0].replace(".", " ").title(),
            role,
            datetime.now(timezone.utc).isoformat(timespec="seconds"),
        ),
    )

    # Re-read rather than trusting a returned id: with two requests from a
    # new key arriving together, one insert is dropped by the conflict
    # clause and only a read gives that request the right row.
    user = by_email(email)
    if user is None:  # pragma: no cover — only if the insert itself failed
        raise RuntimeError(f"Could not create or find user {email}")
    return user


def all_users() -> list[dict[str, Any]]:
    """Every user with their recorded role, for an access review."""
    return adapter.query(
        "SELECT id, email, display_name, role, created_at FROM users ORDER BY id"
    )
