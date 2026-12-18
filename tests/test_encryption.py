"""
Encryption tests — service tokens at rest.

The claim being checked is narrow and worth stating precisely: a copy of
the database, taken without the encryption key, does not contain readable
OAuth tokens. These tests read the raw column rather than going through
the repository's own accessor, because an accessor that decrypts would
report success whether or not anything was ever encrypted.
"""

import pytest

from backend.data_access import crypto
from backend.data_access.repositories import tokens, users
from backend.db import adapter

PLAIN_ACCESS = "ya29.a0-FAKE-access-token-for-tests"
PLAIN_REFRESH = "1//0g-FAKE-refresh-token-for-tests"


@pytest.fixture(scope="module", autouse=True)
def schema(client):
    """Depends on `client` so the application's startup hook has run.

    These tests talk to the repositories directly rather than over HTTP,
    but they still need the tables, and the startup hook is what creates
    them.
    """
    return None


@pytest.fixture
def user_id():
    return int(users.ensure("crypto-test@nexus.test", role="member")["id"])


# ---------------------------------------------------------------------------
# The primitive
# ---------------------------------------------------------------------------


def test_encryption_is_enabled_in_this_configuration():
    """If the key were missing, every test below would pass vacuously."""
    assert crypto.is_enabled(), "NEXUS_ENCRYPTION_KEY is not configured"


def test_round_trip():
    """What goes in comes back out."""
    assert crypto.decrypt(crypto.encrypt(PLAIN_ACCESS)) == PLAIN_ACCESS


def test_ciphertext_does_not_contain_the_plaintext():
    """The obvious check, and the one that catches an encoding masquerading
    as encryption."""
    encrypted = crypto.encrypt(PLAIN_ACCESS)
    assert PLAIN_ACCESS not in encrypted
    assert encrypted.startswith(crypto.PREFIX)


def test_encryption_is_not_deterministic():
    """The same token encrypted twice produces different ciphertext.

    Fernet uses a random IV per message. Without this property, an
    attacker holding the database could tell that two users had connected
    with the same credential, and could recognise a token they had seen
    before, without decrypting anything.
    """
    assert crypto.encrypt(PLAIN_ACCESS) != crypto.encrypt(PLAIN_ACCESS)


def test_none_passes_through():
    """A null refresh token must stay null.

    Encrypting None into the ciphertext of an empty string would make an
    absent token indistinguishable from a real one on read.
    """
    assert crypto.encrypt(None) is None
    assert crypto.decrypt(None) is None


def test_unencrypted_value_is_returned_unchanged():
    """A database written by Version 9 holds clear text.

    Reading must tolerate it, or the upgrade becomes a migration.
    """
    assert crypto.decrypt("plain-legacy-token") == "plain-legacy-token"


def test_tampered_ciphertext_is_rejected():
    """Fernet is authenticated: an altered value fails rather than decoding
    to altered plaintext."""
    encrypted = crypto.encrypt(PLAIN_ACCESS)
    body = encrypted[len(crypto.PREFIX):]
    tampered = crypto.PREFIX + ("A" if body[0] != "A" else "B") + body[1:]

    with pytest.raises(RuntimeError):
        crypto.decrypt(tampered)


def test_wrong_key_cannot_decrypt(monkeypatch):
    """The point of the whole exercise.

    A database copy without the key is unreadable. Simulated by swapping
    the key between writing and reading.
    """
    from cryptography.fernet import Fernet

    encrypted = crypto.encrypt(PLAIN_ACCESS)
    monkeypatch.setenv("NEXUS_ENCRYPTION_KEY", Fernet.generate_key().decode())

    with pytest.raises(RuntimeError):
        crypto.decrypt(encrypted)


# ---------------------------------------------------------------------------
# The repository
# ---------------------------------------------------------------------------


def test_stored_token_is_not_readable_in_the_database(user_id):
    """Read the column directly: this is the claim about a leaked dump."""
    tokens.save(user_id, "gmail", PLAIN_ACCESS, PLAIN_REFRESH, scopes="read")

    stored = tokens.stored_form(user_id, "gmail")
    assert stored is not None
    assert PLAIN_ACCESS not in stored["access_token"]
    assert PLAIN_REFRESH not in stored["refresh_token"]
    assert stored["access_token"].startswith(crypto.PREFIX)
    assert stored["refresh_token"].startswith(crypto.PREFIX)


def test_the_application_still_gets_a_usable_token(user_id):
    """Encryption must be invisible to the plugin that needs the token."""
    tokens.save(user_id, "notion", PLAIN_ACCESS, PLAIN_REFRESH)

    fetched = tokens.get(user_id, "notion")
    assert fetched["access_token"] == PLAIN_ACCESS
    assert fetched["refresh_token"] == PLAIN_REFRESH


def test_no_token_appears_anywhere_in_a_database_dump(user_id):
    """The strongest form of the claim, checked against the whole file.

    Dumps every value in every table and asserts the token is in none of
    them, which also catches a token that leaked into the audit trail, the
    query history or the response cache.
    """
    tokens.save(user_id, "slack", PLAIN_ACCESS, PLAIN_REFRESH)

    tables = [
        row["name"]
        for row in adapter.query(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%'"
        )
    ]
    assert tables, "no tables found — the schema was not created"

    haystack = []
    for table in tables:
        for row in adapter.query(f"SELECT * FROM {table}"):
            haystack.extend(str(value) for value in row.values())
    dump = "\n".join(haystack)

    assert PLAIN_ACCESS not in dump
    assert PLAIN_REFRESH not in dump


def test_revoking_removes_the_row(user_id):
    """Disconnecting a service must delete the credential.

    A token left in the table is still a live grant against the provider
    until it expires, whatever the interface says about being disconnected.
    """
    tokens.save(user_id, "calendar", PLAIN_ACCESS)
    assert "calendar" in tokens.connected_services(user_id)

    assert tokens.revoke(user_id, "calendar") is True
    assert tokens.get(user_id, "calendar") is None
    assert "calendar" not in tokens.connected_services(user_id)


def test_health_reports_encryption_state(client):
    """A service running without encryption should be visible from outside."""
    assert client.get("/api/health").json()["token_encryption"] == "enabled"
