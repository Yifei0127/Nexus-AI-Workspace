#!/usr/bin/env python3
"""
Nexus — Version 10 demonstration.

Walks every security and scalability feature end to end and prints what
happened, so the behaviour can be shown without clicking through an
interface or reading a test report. Continuous integration runs this too:
if the demonstration stops working, the build fails.

It talks to the application over HTTP through FastAPI's test client
rather than by calling functions directly, so what is demonstrated is what
a real client would get — middleware, status codes and headers included.

Nothing external is needed. The database is a throwaway SQLite file in a
temporary directory, the plugins read fixtures, and the keys are generated
here and discarded when the process ends.

    python scripts/demo.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# --- configuration, set before backend is imported -------------------------

_TEMP = tempfile.mkdtemp(prefix="nexus-demo-")
os.environ["NEXUS_DB_BACKEND"] = "sqlite"
os.environ["NEXUS_SQLITE_PATH"] = str(Path(_TEMP) / "demo.db")

ADMIN_KEY = "demo-admin-key-aaaaaaaaaaaa"
MEMBER_KEY = "demo-member-key-bbbbbbbbbbb"
VIEWER_KEY = "demo-viewer-key-ccccccccccc"
OTHER_KEY = "demo-other-key-ddddddddddd"

os.environ["NEXUS_API_KEYS"] = ",".join(
    [
        f"admin:ghipbumm@nexus.demo:{ADMIN_KEY}",
        f"member:sumukh@nexus.demo:{MEMBER_KEY}",
        f"viewer:dashboard@nexus.demo:{VIEWER_KEY}",
        f"member:yifei@nexus.demo:{OTHER_KEY}",
    ]
)

from cryptography.fernet import Fernet  # noqa: E402

os.environ.setdefault("NEXUS_ENCRYPTION_KEY", Fernet.generate_key().decode())

# A low viewer limit so the rate limiter can be demonstrated in a few
# requests rather than a hundred and twenty.
os.environ["NEXUS_RATE_LIMIT_VIEWER"] = "5"

import logging  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from backend.api import rate_limit  # noqa: E402
from backend.data_access import crypto  # noqa: E402
from backend.data_access.repositories import tokens, users  # noqa: E402
from backend.main import app  # noqa: E402

# The application's own logging would interleave with this script's
# output. Warnings and errors still show.
logging.getLogger("nexus.api").setLevel(logging.WARNING)

PASSED = 0
FAILED = 0


def heading(text: str) -> None:
    print(f"\n{text}\n{'─' * len(text)}")


def check(description: str, condition: bool, note: str = "") -> None:
    """Print one result and remember whether it held."""
    global PASSED, FAILED
    if condition:
        PASSED += 1
        mark = "  ok  "
    else:
        FAILED += 1
        mark = " FAIL "
    suffix = f"  — {note}" if note else ""
    print(f"[{mark}] {description}{suffix}")


def key(value: str) -> dict[str, str]:
    return {"X-API-Key": value}


def main() -> int:
    print("Nexus — Version 10 demonstration")
    print(f"Database: throwaway SQLite at {os.environ['NEXUS_SQLITE_PATH']}")

    with TestClient(app) as client:

        # -------------------------------------------------------------
        heading("1. Health and configuration")

        health = client.get("/api/health")
        body = health.json()
        print(f"    version          {body['version']}")
        print(f"    database         {body['database']}")
        print(f"    plugins loaded   {body['plugins']}")
        print(f"    authentication   {body['auth']}")
        print(f"    token encryption {body['token_encryption']}")

        check("health endpoint is public", health.status_code == 200)
        check("authentication is on", body["auth"] == "enabled")
        check("token encryption is on", body["token_encryption"] == "enabled")

        # -------------------------------------------------------------
        heading("2. Authentication")

        check(
            "no key is refused with 401",
            client.get("/api/items").status_code == 401,
            "a client is told to authenticate",
        )
        check(
            "a wrong key is refused with 403",
            client.get("/api/items", headers=key("wrong")).status_code == 403,
            "a client is told the credential is not accepted",
        )
        check(
            "a valid key is accepted",
            client.get("/api/items", headers=key(MEMBER_KEY)).status_code == 200,
        )

        # -------------------------------------------------------------
        heading("3. Role-based access control")

        for label, k in (("admin", ADMIN_KEY), ("member", MEMBER_KEY), ("viewer", VIEWER_KEY)):
            me = client.get("/api/me", headers=key(k)).json()
            print(f"    {label:<7} {me['email']:<24} role={me['role']}")

        check(
            "viewer may read",
            client.get("/api/items", headers=key(VIEWER_KEY)).status_code == 200,
        )
        check(
            "viewer may not write",
            client.post(
                "/api/items", headers=key(VIEWER_KEY), json={"title": "nope"}
            ).status_code == 403,
        )

        created = client.post(
            "/api/items",
            headers=key(MEMBER_KEY),
            json={"title": "Draft the sprint summary", "priority": "high"},
        )
        check("member may write", created.status_code == 201)
        item_id = created.json()["id"]

        check(
            "member may not delete",
            client.delete(
                f"/api/items/{item_id}", headers=key(MEMBER_KEY)
            ).status_code == 403,
            "deletion is irreversible, so it is held at admin",
        )
        check(
            "member may not read the audit trail",
            client.get("/api/audit", headers=key(MEMBER_KEY)).status_code == 403,
        )

        # -------------------------------------------------------------
        heading("4. Tenant isolation")

        mine = client.get("/api/items?status=all", headers=key(MEMBER_KEY)).json()
        theirs = client.get("/api/items?status=all", headers=key(OTHER_KEY)).json()
        print(f"    sumukh@nexus.demo sees {len(mine)} item(s)")
        print(f"    yifei@nexus.demo  sees {len(theirs)} item(s)")

        check(
            "another member cannot list the item",
            item_id not in {row["id"] for row in theirs},
        )
        check(
            "another member fetching it by id gets 404, not 403",
            client.get(f"/api/items/{item_id}", headers=key(OTHER_KEY)).status_code == 404,
            "403 would confirm the id exists",
        )
        check(
            "an admin of another tenant cannot read it either",
            client.get(f"/api/items/{item_id}", headers=key(ADMIN_KEY)).status_code == 404,
            "a higher role grants more operations, not other people's data",
        )

        # -------------------------------------------------------------
        heading("5. Encryption at rest")

        token_user = int(users.ensure("sumukh@nexus.demo")["id"])
        secret = "ya29.FAKE-oauth-token-for-the-demonstration"
        tokens.save(token_user, "gmail", secret, "refresh-FAKE-value")

        stored = tokens.stored_form(token_user, "gmail")["access_token"]
        print(f"    plain token      {secret}")
        print(f"    stored in the db {stored[:48]}…")

        check("the stored value is not the token", secret not in stored)
        check("the stored value is marked as ciphertext", stored.startswith(crypto.PREFIX))
        check(
            "the application still reads a usable token",
            tokens.get(token_user, "gmail")["access_token"] == secret,
        )
        check(
            "the same token encrypts differently each time",
            crypto.encrypt(secret) != crypto.encrypt(secret),
            "a random IV per message, so repeats are not recognisable",
        )

        # -------------------------------------------------------------
        heading("6. Rate limiting")

        # The viewer key has already spent part of its allowance on the
        # role checks in section 3, so the counters are cleared first and
        # the window starts here. Without this the section would report a
        # refusal after two requests rather than five, which is correct
        # behaviour but reads as a fault.
        rate_limit.limiter.reset()

        codes = [
            client.get("/api/items", headers=key(VIEWER_KEY)).status_code
            for _ in range(7)
        ]
        print(f"    viewer limit 5/min, seven requests → {codes}")

        check("the first five are served", codes[:5] == [200] * 5)
        check("the sixth is refused with 429", codes[5] == 429)

        refused = client.get("/api/items", headers=key(VIEWER_KEY))
        check(
            "the refusal carries Retry-After",
            int(refused.headers.get("retry-after", 0)) > 0,
        )
        check(
            "a different key is unaffected",
            client.get("/api/items", headers=key(MEMBER_KEY)).status_code == 200,
            "callers are counted by key, not by address",
        )
        check(
            "health is never throttled",
            client.get("/api/health").status_code == 200,
            "throttling the liveness check would fake an outage",
        )

        # -------------------------------------------------------------
        heading("7. Security response headers")

        response = client.get("/api/health")
        for name in (
            "x-content-type-options",
            "x-frame-options",
            "referrer-policy",
            "content-security-policy",
        ):
            print(f"    {name:<26} {response.headers.get(name)}")

        check("nosniff is set", response.headers.get("x-content-type-options") == "nosniff")
        check("framing is denied", response.headers.get("x-frame-options") == "DENY")
        check(
            "the server version is not advertised",
            response.headers.get("server") == "Nexus",
        )
        check(
            "HSTS is not sent over plain HTTP",
            "strict-transport-security" not in response.headers,
            "it would pin localhost to HTTPS for a year",
        )

        # -------------------------------------------------------------
        heading("8. Audit trail")

        trail = client.get("/api/audit?limit=20", headers=key(ADMIN_KEY)).json()
        for row in trail[:6]:
            actor = row["actor_email"] or "—"
            print(f"    {row['outcome']:<8} {row['action']:<16} {actor}")

        actions = {row["action"] for row in trail}
        check("an admin can read the trail", isinstance(trail, list) and bool(trail))
        check("refusals are recorded", "authz.denied" in actions)
        check("writes are recorded", "item.create" in actions)
        check(
            "no credential appears in the trail",
            not any(ADMIN_KEY in str(row) or MEMBER_KEY in str(row) for row in trail),
        )

        # -------------------------------------------------------------
        heading("9. Operational metrics")

        stats = client.get("/api/metrics", headers=key(MEMBER_KEY)).json()
        for name in (
            "uptime_seconds", "registered_plugins", "open_items",
            "cache_entries_live", "audit_denials",
        ):
            print(f"    {name:<20} {stats[name]}")

        check("metrics require a key", client.get("/api/metrics").status_code == 401)
        check("denials are counted", stats["audit_denials"] > 0)

    # -----------------------------------------------------------------
    heading("Result")
    print(f"{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
