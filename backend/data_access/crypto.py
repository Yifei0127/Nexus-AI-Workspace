"""
Data access tier — encryption of secrets at rest.

Closes the limitation the token repository has carried since Version 4:
"Version 4 stores placeholder values because the plugins read fixtures.
Before deployment these must be encrypted at rest."

What is protected and from what. The threat is not an attacker who has
compromised the running server — that process must be able to decrypt
tokens to use them, so nothing here stops it. The threat is a copy of the
database leaking without the application: a dump checked into a repository
by mistake, a backup file, an exported table shared to debug something, or
a hosted database whose credentials are reused. In every one of those the
key is not in the copy, and an OAuth token that would otherwise grant
someone's mail is unreadable.

Fernet, from the `cryptography` package, is used rather than a hand-rolled
construction. It is AES-128 in CBC mode with an HMAC-SHA256 authentication
tag and a random IV per message, and it is authenticated: a modified
ciphertext fails to decrypt rather than returning altered plaintext. The
rule being followed is the ordinary one — use a reviewed implementation of
a standard construction, because the ways to get this wrong are not
visible in the output.

The key comes from the environment and is never committed:

    NEXUS_ENCRYPTION_KEY=<44-character urlsafe base64 key>

Generate one with:

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Two deliberate design decisions:

1.  With no key configured, values are stored in clear text and a warning
    is logged once. The alternative — refusing to start — would mean the
    project could not be run or marked without a key being distributed,
    and the plugins currently hold fixture placeholders rather than real
    credentials. The warning makes the state visible instead of silent.

2.  Decryption accepts a value that is not encrypted and returns it
    unchanged. A database written before this version holds clear-text
    tokens, and a read path that raised on them would make the upgrade a
    migration rather than a deployment. Every encrypted value carries a
    short prefix, so "is this encrypted" is a string test and never a
    guess at whether arbitrary bytes happen to parse.
"""

import logging
import os

logger = logging.getLogger("nexus.crypto")

# Marks a stored value as ciphertext. Explicit rather than inferred: it
# makes a mixed table readable during the upgrade, and it means a clear
# value that happens to look like base64 is never fed to the decrypter.
PREFIX = "enc:v1:"

_warned = False


def _fernet():
    """Return a Fernet instance, or None when no key is configured."""
    global _warned

    key = os.environ.get("NEXUS_ENCRYPTION_KEY", "").strip()
    if not key:
        if not _warned:
            logger.warning(
                "NEXUS_ENCRYPTION_KEY is not set — service tokens are being "
                "stored in clear text. Set it before storing a real credential."
            )
            _warned = True
        return None

    try:
        from cryptography.fernet import Fernet

        return Fernet(key.encode())
    except ImportError:
        if not _warned:
            logger.error(
                "NEXUS_ENCRYPTION_KEY is set but the cryptography package is "
                "not installed — storing in clear text. Run: pip install -r "
                "requirements.txt"
            )
            _warned = True
        return None
    except Exception:
        # An invalid key is a configuration fault, not a runtime one. It is
        # reported loudly and once; the service still starts, consistent
        # with the no-key case above.
        if not _warned:
            logger.error(
                "NEXUS_ENCRYPTION_KEY is not a valid Fernet key — storing in "
                "clear text. Generate one with Fernet.generate_key()."
            )
            _warned = True
        return None


def is_enabled() -> bool:
    """Whether encryption is active. Surfaced by the health endpoint."""
    return _fernet() is not None


def encrypt(value: str | None) -> str | None:
    """Encrypt a value for storage.

    None passes through: a column that holds no refresh token should stay
    null rather than becoming the ciphertext of an empty string, which
    would be indistinguishable from a real one when read back.
    """
    if value is None:
        return None

    cipher = _fernet()
    if cipher is None:
        return value

    return PREFIX + cipher.encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(value: str | None) -> str | None:
    """Reverse `encrypt`, tolerating a value written before this version.

    A value without the prefix is returned unchanged. A prefixed value that
    will not decrypt — the wrong key, or a row altered in the database —
    raises, because silently returning a broken credential would surface
    later as a confusing authentication failure against the service rather
    than here, where the cause is obvious.
    """
    if value is None or not value.startswith(PREFIX):
        return value

    cipher = _fernet()
    if cipher is None:
        raise RuntimeError(
            "A stored token is encrypted but NEXUS_ENCRYPTION_KEY is not set. "
            "The key that wrote these values is required to read them."
        )

    from cryptography.fernet import InvalidToken

    try:
        return cipher.decrypt(value[len(PREFIX):].encode("ascii")).decode("utf-8")
    except InvalidToken as error:
        raise RuntimeError(
            "A stored token could not be decrypted. Either NEXUS_ENCRYPTION_KEY "
            "has changed since it was written, or the stored value was altered."
        ) from error
