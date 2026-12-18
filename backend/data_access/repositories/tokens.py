"""
Data access tier — OAuth token repository.

The only module that reads or writes service credentials. Plugins ask for
a token by service name; nothing in the application or presentation tiers
can see one, which is why authentication sits in this tier.

Version 10 encrypts access and refresh tokens at rest, closing the
limitation this file has carried since Version 4. Encryption happens here
rather than in the database adapter or in the plugins, for two reasons.
The adapter is generic and does not know which columns hold secrets;
doing it there would mean encrypting everything or teaching the adapter
about this schema. The plugins are the wrong side of the boundary: they
should ask for a usable token and receive one, which keeps a plugin author
from being able to store a credential unencrypted by forgetting a step.

The expiry, scopes and service name are stored in clear text on purpose.
They are not secrets, and leaving them readable means a query can find
tokens that are about to expire, or every token holding a given scope,
without decrypting every row.
"""

from datetime import datetime, timezone
from typing import Any

from ...db import adapter
from .. import crypto


def save(
    user_id: int,
    service: str,
    access_token: str,
    refresh_token: str | None = None,
    expires_at: str | None = None,
    scopes: str | None = None,
) -> None:
    """Insert or replace the token for one user and service.

    Both token values are encrypted before they reach SQL, so a credential
    never appears in a query log or a statement trace.
    """
    adapter.execute(
        """
        INSERT INTO oauth_tokens
            (user_id, service, access_token, refresh_token,
             expires_at, scopes, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (user_id, service) DO UPDATE SET
            access_token  = EXCLUDED.access_token,
            refresh_token = EXCLUDED.refresh_token,
            expires_at    = EXCLUDED.expires_at,
            scopes        = EXCLUDED.scopes,
            updated_at    = EXCLUDED.updated_at
        """,
        (
            user_id,
            service,
            crypto.encrypt(access_token),
            crypto.encrypt(refresh_token),
            expires_at,
            scopes,
            datetime.now(timezone.utc).isoformat(timespec="seconds"),
        ),
    )


def get(user_id: int, service: str) -> dict[str, Any] | None:
    """Return the stored token for one service, decrypted, or None.

    The caller receives a usable token and never sees the stored form.
    """
    row = adapter.query_one(
        """
        SELECT service, access_token, refresh_token, expires_at, scopes
        FROM oauth_tokens
        WHERE user_id = ? AND service = ?
        """,
        (user_id, service),
    )
    if row is None:
        return None

    row["access_token"] = crypto.decrypt(row["access_token"])
    row["refresh_token"] = crypto.decrypt(row["refresh_token"])
    return row


def stored_form(user_id: int, service: str) -> dict[str, Any] | None:
    """Return the row exactly as it sits in the database, undecrypted.

    Exists so the test suite can assert that what was written is not the
    plain token — a claim that cannot be made from `get`, which decrypts.
    Nothing in the application calls this.
    """
    return adapter.query_one(
        "SELECT access_token, refresh_token FROM oauth_tokens "
        "WHERE user_id = ? AND service = ?",
        (user_id, service),
    )


def connected_services(user_id: int) -> set[str]:
    """Names of services this user holds a token for.

    No decryption: the question is whether a row exists, which the stored
    form answers just as well as the plain one.
    """
    rows = adapter.query(
        "SELECT service FROM oauth_tokens WHERE user_id = ? AND access_token IS NOT NULL",
        (user_id,),
    )
    return {row["service"] for row in rows}


def revoke(user_id: int, service: str) -> bool:
    """Delete the stored credential for one service.

    Disconnecting a service must remove the credential rather than mark it
    unused: a token left in the table is still a live grant against the
    provider until it expires.
    """
    return adapter.execute(
        "DELETE FROM oauth_tokens WHERE user_id = ? AND service = ?",
        (user_id, service),
    ) > 0
