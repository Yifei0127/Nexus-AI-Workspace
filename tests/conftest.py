"""
Test fixtures.

Configuration in Nexus is read from the environment at import time, which
is right for a running service — it is read once and cannot drift — but it
means the environment has to be set before `backend` is imported for the
first time. That is why this file sets the variables at module scope,
above the imports, rather than inside a fixture.

Everything here runs against a throwaway SQLite file in a temporary
directory, so the tests never touch the database a demonstration uses and
never need a network or a Supabase account.
"""

import os
import sys
import tempfile
from pathlib import Path

# The project root, so `import backend` works when pytest is run from
# anywhere rather than only from the root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# --- environment, set before backend is imported ---------------------------

_TEMP_DIR = tempfile.mkdtemp(prefix="nexus-tests-")
os.environ["NEXUS_SQLITE_PATH"] = str(Path(_TEMP_DIR) / "test.db")
os.environ["NEXUS_DB_BACKEND"] = "sqlite"

# Three keys, three roles, three different users. The admin and the member
# are separate people, which is what makes the isolation test meaningful:
# if they shared an email, the test would pass without isolation existing.
ADMIN_KEY = "test-admin-key-0000000000"
MEMBER_KEY = "test-member-key-000000000"
VIEWER_KEY = "test-viewer-key-000000000"
OTHER_KEY = "test-other-member-key-000"

ADMIN_EMAIL = "admin@nexus.test"
MEMBER_EMAIL = "member@nexus.test"
VIEWER_EMAIL = "viewer@nexus.test"
OTHER_EMAIL = "other@nexus.test"

os.environ["NEXUS_API_KEYS"] = ",".join(
    [
        f"admin:{ADMIN_EMAIL}:{ADMIN_KEY}",
        f"member:{MEMBER_EMAIL}:{MEMBER_KEY}",
        f"viewer:{VIEWER_EMAIL}:{VIEWER_KEY}",
        f"member:{OTHER_EMAIL}:{OTHER_KEY}",
    ]
)

# A real Fernet key, generated here rather than hard-coded, so the test
# suite proves the encryption path works without a key being committed.
from cryptography.fernet import Fernet  # noqa: E402

os.environ["NEXUS_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

# A high limit by default so ordinary tests are not throttled; the rate
# limit test overrides it for itself.
os.environ["NEXUS_RATE_LIMIT_ADMIN"] = "10000"
os.environ["NEXUS_RATE_LIMIT_MEMBER"] = "10000"
os.environ["NEXUS_RATE_LIMIT_VIEWER"] = "10000"

# --- imports that depend on the above --------------------------------------

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.api import rate_limit  # noqa: E402
from backend.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client():
    """A test client with the application's startup hook run.

    Used as a context manager so FastAPI's startup event fires and the
    schema is created, which a bare TestClient(app) would skip.
    """
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def reset_rate_limiter():
    """Clear the counters between tests.

    The limiter holds state across requests by design, so without this a
    test that makes many calls would use up the allowance of the test that
    runs after it, and the suite would fail differently depending on the
    order it ran in.
    """
    rate_limit.limiter.reset()
    yield
    rate_limit.limiter.reset()


def headers(key: str) -> dict[str, str]:
    """Request headers for one API key."""
    return {"X-API-Key": key}
