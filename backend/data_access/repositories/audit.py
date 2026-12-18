"""
Data access tier — security audit trail.

Separate from the application log on purpose. The log in `logs/` exists to
diagnose a fault, is written at whatever level is configured, and rotates
away after a few megabytes. This table exists to answer a different
question — who did what, and was it allowed — and must survive long enough
to be useful after the fact.

What is recorded: authentication failures, authorisation refusals, and
every write or delete that succeeded. What is not: the body of any
request. Recording the payload would copy item titles, questions and
anything else a user typed into a second table that would then need the
same protection as the first, which is a poor trade for information the
work_items table already holds.

Writing to this table must never be the reason a request fails, so every
call is wrapped: an audit write that raises is logged and swallowed. The
alternative — a 500 because the audit insert failed — would turn a
logging fault into an outage.
"""

import logging
from datetime import datetime, timezone
from typing import Any

from ...db import adapter

logger = logging.getLogger("nexus.audit")


def record(
    action: str,
    outcome: str,
    actor_email: str | None = None,
    actor_role: str | None = None,
    target: str | None = None,
    detail: str | None = None,
) -> None:
    """Append one event.

    Args:
        action:  What was attempted, e.g. "item.delete", "auth.failed".
        outcome: "allowed" or "denied".
        actor_email: Who, when the request authenticated.
        actor_role:  The role they presented.
        target:  What was acted on, e.g. "item:42".
        detail:  Short free text. Never a credential, never a payload.
    """
    try:
        adapter.execute(
            """
            INSERT INTO audit_log
                (occurred_at, actor_email, actor_role, action, target, outcome, detail)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
                actor_email,
                actor_role,
                action,
                target,
                outcome,
                detail,
            ),
        )
    except Exception as error:  # noqa: BLE001
        logger.error("Could not write audit event %s: %s", action, error)


def recent(limit: int = 50) -> list[dict[str, Any]]:
    """Most recent events first, for the admin review endpoint."""
    return adapter.query(
        """
        SELECT id, occurred_at, actor_email, actor_role, action, target, outcome, detail
        FROM audit_log
        ORDER BY occurred_at DESC, id DESC
        LIMIT ?
        """,
        (limit,),
    )


def count_denied() -> int:
    """How many refusals are on record. Surfaced by the metrics endpoint."""
    row = adapter.query_one(
        "SELECT COUNT(*) AS n FROM audit_log WHERE outcome = 'denied'"
    )
    return int(row["n"]) if row else 0
