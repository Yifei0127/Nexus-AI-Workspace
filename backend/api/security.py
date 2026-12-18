"""
API boundary — authentication, authorisation and tenant isolation.

Version 5 introduced API key authentication: a request either carried a
valid key or it did not. That answers "who is calling" but not "what may
they do" or "whose data is this", which is the gap Version 10 closes.

Three concerns live here, in the order a request meets them:

1.  Authentication — is this key one we issued?
2.  Authorisation — does the role attached to that key permit this
    operation? (`require_role`)
3.  Isolation — which user's rows may this key see? (`Principal.email`)

Key format
----------
Keys are still read from the environment, never from source, so nothing
committed to the repository is a credential:

    NEXUS_API_KEYS=admin:ghipbumm@nexus.app:key-one,member:yifei@nexus.app:key-two

Each entry is `role:email:key`. Two shorter forms are accepted so that a
Version 5 configuration still runs unchanged:

    key                 role defaults to member, user defaults to the local user
    role:key            named role, default local user
    role:email:key      named role, isolated to that user's rows

Roles
-----
    admin   Full access, including deleting items and clearing the cache.
    member  Read and write their own items. The ordinary caller.
    viewer  Read only. Intended for a dashboard or a reporting workflow
            that should never be able to change anything.

The role model is deliberately small. Three roles with a strict ordering
cover every operation this API exposes, and a flat ordering can be checked
with one comparison rather than a permission matrix that would have to be
maintained alongside the routes. If a future requirement does not fit an
ordering — a role that may delete but not read — this becomes a set of
permissions per role, and `require_role` is the only function that changes.

Comparison uses secrets.compare_digest rather than ==, because a plain
comparison exits at the first differing byte and the time it takes leaks
how much of the key was correct.

With no keys configured the API runs open as a single local admin and logs
a warning on startup. That keeps the project runnable for review without
credentials, and the warning makes the state obvious rather than silent.
"""

import logging
import os
import secrets
from dataclasses import dataclass
from enum import Enum

from fastapi import Depends, Header, HTTPException, status

logger = logging.getLogger("nexus.security")

API_KEY_HEADER = "X-API-Key"


class Role(str, Enum):
    """What a caller is permitted to do.

    Ordered: every admin may do what a member may do, and every member
    what a viewer may. `rank` turns that sentence into a comparison.
    """

    ADMIN = "admin"
    MEMBER = "member"
    VIEWER = "viewer"

    @property
    def rank(self) -> int:
        return _RANKS[self]


_RANKS = {Role.VIEWER: 0, Role.MEMBER: 1, Role.ADMIN: 2}

DEFAULT_LOCAL_EMAIL = "local@nexus.app"


@dataclass(frozen=True)
class Principal:
    """The authenticated caller.

    Frozen because a route must not be able to promote itself by assigning
    to `role` partway through handling a request.

    Attributes:
        key:   The presented API key. Held so a rate limiter can count per
               caller rather than per address, which would lump every
               client behind one proxy together.
        role:  What this caller may do.
        email: Whose rows this caller sees. Two keys with different emails
               cannot read each other's items, which is the isolation
               boundary.
    """

    key: str
    role: Role
    email: str

    @property
    def is_anonymous(self) -> bool:
        return self.key == "anonymous"


def _parse_entry(entry: str) -> tuple[str, Principal] | None:
    """Turn one comma-separated configuration entry into a principal.

    Returns None for an entry that cannot be parsed, so one malformed key
    does not stop the service from starting with the rest.
    """
    parts = [part.strip() for part in entry.split(":")]

    if len(parts) == 1:
        role_name, email, key = Role.MEMBER.value, DEFAULT_LOCAL_EMAIL, parts[0]
    elif len(parts) == 2:
        role_name, email, key = parts[0], DEFAULT_LOCAL_EMAIL, parts[1]
    elif len(parts) == 3:
        role_name, email, key = parts
    else:
        logger.warning("Ignoring malformed NEXUS_API_KEYS entry (too many fields)")
        return None

    if not key:
        return None

    try:
        role = Role(role_name.lower())
    except ValueError:
        logger.warning("Ignoring API key with unknown role %r", role_name)
        return None

    return key, Principal(key=key, role=role, email=email or DEFAULT_LOCAL_EMAIL)


def _configured_principals() -> dict[str, Principal]:
    """Parse NEXUS_API_KEYS into a key-to-principal mapping."""
    raw = os.environ.get("NEXUS_API_KEYS", "")
    principals: dict[str, Principal] = {}
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        parsed = _parse_entry(entry)
        if parsed is not None:
            key, principal = parsed
            principals[key] = principal
    return principals


PRINCIPALS = _configured_principals()
AUTH_ENABLED = bool(PRINCIPALS)

# Used when authentication is switched off, so routes downstream always
# receive a Principal and never have to test for None.
ANONYMOUS = Principal(key="anonymous", role=Role.ADMIN, email=DEFAULT_LOCAL_EMAIL)

if not AUTH_ENABLED:
    logger.warning(
        "NEXUS_API_KEYS is not set — the API is running without authentication "
        "as a single local admin. Set it before exposing this service beyond "
        "localhost."
    )


def reload_principals() -> None:
    """Re-read the environment.

    Module-level configuration is read once at import, which is right for a
    running service but wrong for a test that needs to present a different
    set of keys. The test suite calls this after setting the variable.
    """
    global PRINCIPALS, AUTH_ENABLED
    PRINCIPALS = _configured_principals()
    AUTH_ENABLED = bool(PRINCIPALS)


def _audit(action: str, outcome: str, **fields) -> None:
    """Record a security event, without letting the audit tier break auth.

    Imported inside the function rather than at module scope. This module
    sits in the API tier and the audit repository sits in the data access
    tier; a module-level import would make the API tier fail to load if the
    database were unavailable, which would take authentication down with
    it. Deferring the import keeps the dependency to the moment it is used.

    A failed authentication is recorded, which means an attacker can append
    rows by sending bad keys. The rate limiter does not bound this: it
    counts by API key, and an unrecognised key is deliberately not counted,
    because counting an attacker-supplied string would let anyone fill the
    limiter's own dictionary instead. So the audit table can be grown by a
    flood of bad keys.

    This is a known limitation rather than an oversight, and it is listed
    as one in the Version 10 documentation. The row holds no
    attacker-controlled text, so the cost is disk rather than injection,
    and not recording failed attempts would remove the one signal that an
    attack is happening at all — which is a worse trade. The fix is to
    count failures per source address at the proxy or load balancer, where
    the address is trustworthy, rather than in this process.
    """
    try:
        from ..data_access.repositories import audit

        audit.record(action=action, outcome=outcome, **fields)
    except Exception as error:  # noqa: BLE001
        logger.error("Could not record security event %s: %s", action, error)


async def require_api_key(x_api_key: str | None = Header(default=None)) -> Principal:
    """FastAPI dependency that rejects a request without a valid key.

    Returns:
        The Principal behind the key, which routes receive by declaring a
        parameter of that type.

    Raises:
        HTTPException: 401 when the header is missing, 403 when it is
            present but wrong. The distinction matters to a client: the
            first means "authenticate", the second means "your credential
            is not accepted".
    """
    if not AUTH_ENABLED:
        return ANONYMOUS

    if x_api_key is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Missing {API_KEY_HEADER} header",
            headers={"WWW-Authenticate": API_KEY_HEADER},
        )

    # Every configured key is compared, and with compare_digest rather than
    # ==, so neither the time taken nor the number of comparisons depends
    # on which key was presented or how far it matched. A dict lookup would
    # be faster and would leak exactly that.
    matched: Principal | None = None
    for key, principal in PRINCIPALS.items():
        if secrets.compare_digest(x_api_key, key):
            matched = principal

    if matched is None:
        # The key itself is never logged or audited: the log file is not a
        # credential store, and a rejected key may well be a valid key for
        # another system that someone pasted into the wrong client.
        logger.warning("Rejected request with invalid API key")
        _audit("auth.invalid_key", "denied", detail="unrecognised key presented")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid API key",
        )

    return matched


def require_role(minimum: Role):
    """Build a dependency that requires at least `minimum`.

    Used as `dependencies=[Depends(require_role(Role.ADMIN))]` on a route.
    Returning a closure rather than writing one dependency per role keeps
    the rule in one place; the routes read as a statement of who may call
    them.

    A caller who authenticated but lacks the role gets 403, not 404: the
    resource exists and the answer is that they may not act on it. The
    attempt is logged, because a member repeatedly calling an admin route
    is worth seeing.
    """

    async def dependency(principal: Principal = Depends(require_api_key)) -> Principal:
        if principal.role.rank < minimum.rank:
            logger.warning(
                "Role check failed: %s attempted an operation requiring %s",
                principal.role.value,
                minimum.value,
            )
            _audit(
                "authz.denied", "denied",
                actor_email=principal.email,
                actor_role=principal.role.value,
                detail=f"requires {minimum.value}",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This operation requires the {minimum.value} role",
            )
        return principal

    return dependency
