"""
Security tests — authentication, authorisation, isolation and headers.

Each test states the rule it is checking in its docstring, so a failure
reports which security property broke rather than only which assertion
did.

These are the tests that would have to pass before this service could be
exposed beyond localhost, which is why they are the ones that exist. There
is no test asserting that a 200 response contains a particular item title;
that is already covered by the demonstration script, and a test that
re-checks working behaviour is cheaper to write than one that checks a
property nobody has verified.
"""

from conftest import (
    ADMIN_EMAIL,
    ADMIN_KEY,
    MEMBER_EMAIL,
    MEMBER_KEY,
    OTHER_KEY,
    VIEWER_KEY,
    headers,
)

# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


def test_health_is_public(client):
    """Monitoring must be able to check liveness without a credential."""
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_missing_key_is_401(client):
    """A request with no key is told to authenticate, not that it is wrong."""
    response = client.get("/api/items")
    assert response.status_code == 401
    assert "X-API-Key" in response.headers.get("www-authenticate", "")


def test_invalid_key_is_403(client):
    """A key that was presented but is not ours is refused, not challenged.

    The distinction matters to a client: 401 means "authenticate", 403
    means "your credential is not accepted". A client that gets 403 should
    stop retrying rather than re-sending the same key.
    """
    response = client.get("/api/items", headers=headers("not-a-real-key"))
    assert response.status_code == 403


def test_valid_key_is_accepted(client):
    """The ordinary path still works."""
    response = client.get("/api/items", headers=headers(MEMBER_KEY))
    assert response.status_code == 200


def test_key_is_never_echoed(client):
    """A refusal must not quote the key back.

    An error message containing the presented credential ends up in a
    browser console, a log aggregator and a screenshot in a bug report.
    """
    secret = "some-wrong-key-abcdef"
    response = client.get("/api/items", headers=headers(secret))
    assert secret not in response.text


# ---------------------------------------------------------------------------
# Authorisation — role-based access control
# ---------------------------------------------------------------------------


def test_viewer_can_read(client):
    """The lowest role can read, which is what it is for."""
    assert client.get("/api/items", headers=headers(VIEWER_KEY)).status_code == 200


def test_viewer_cannot_write(client):
    """A read-only key must not be able to create an item."""
    response = client.post(
        "/api/items", headers=headers(VIEWER_KEY), json={"title": "Should not exist"}
    )
    assert response.status_code == 403
    assert "member" in response.json()["detail"]


def test_member_can_write(client):
    """The ordinary working role can create."""
    response = client.post(
        "/api/items",
        headers=headers(MEMBER_KEY),
        json={"title": "Member item", "priority": "high"},
    )
    assert response.status_code == 201
    assert response.json()["title"] == "Member item"


def test_member_cannot_delete(client):
    """Deletion is irreversible, so it is held above the everyday role."""
    created = client.post(
        "/api/items", headers=headers(MEMBER_KEY), json={"title": "To delete"}
    ).json()

    response = client.delete(f"/api/items/{created['id']}", headers=headers(MEMBER_KEY))
    assert response.status_code == 403
    assert "admin" in response.json()["detail"]

    # And the refusal was real: the item is still there afterwards.
    assert client.get(
        f"/api/items/{created['id']}", headers=headers(MEMBER_KEY)
    ).status_code == 200


def test_admin_can_delete(client):
    """The role that is allowed to delete, can."""
    created = client.post(
        "/api/items", headers=headers(ADMIN_KEY), json={"title": "Admin's item"}
    ).json()

    assert client.delete(
        f"/api/items/{created['id']}", headers=headers(ADMIN_KEY)
    ).status_code == 204
    assert client.get(
        f"/api/items/{created['id']}", headers=headers(ADMIN_KEY)
    ).status_code == 404


def test_member_cannot_read_the_audit_trail(client):
    """The record of who did what is an administrative view."""
    assert client.get("/api/audit", headers=headers(MEMBER_KEY)).status_code == 403


def test_admin_can_read_the_audit_trail(client):
    """And the audit trail actually contains the refusals above."""
    response = client.get("/api/audit", headers=headers(ADMIN_KEY))
    assert response.status_code == 200
    actions = {row["action"] for row in response.json()}
    assert "authz.denied" in actions, "role refusals are not being recorded"


def test_roles_are_ordered(client):
    """Admin inherits everything a member may do, rather than being a peer."""
    response = client.post(
        "/api/items", headers=headers(ADMIN_KEY), json={"title": "Admin writing"}
    )
    assert response.status_code == 201


# ---------------------------------------------------------------------------
# Tenant isolation
# ---------------------------------------------------------------------------


def test_each_key_resolves_to_its_own_user(client):
    """Two keys are two users, not one shared local account."""
    member = client.get("/api/me", headers=headers(MEMBER_KEY)).json()
    admin = client.get("/api/me", headers=headers(ADMIN_KEY)).json()

    assert member["email"] == MEMBER_EMAIL
    assert admin["email"] == ADMIN_EMAIL
    assert member["id"] != admin["id"]
    assert member["role"] == "member"
    assert admin["role"] == "admin"


def test_one_tenant_cannot_list_anothers_items(client):
    """The central isolation claim.

    Two members with different keys. What one creates must not appear in
    the other's list.
    """
    created = client.post(
        "/api/items",
        headers=headers(MEMBER_KEY),
        json={"title": "Private to the member"},
    ).json()

    visible = client.get("/api/items?status=all&limit=500", headers=headers(OTHER_KEY)).json()
    titles = {row["title"] for row in visible}
    assert "Private to the member" not in titles

    # And the owner can still see it, so the test is not passing because
    # the item was never created.
    own = client.get("/api/items?status=all&limit=500", headers=headers(MEMBER_KEY)).json()
    assert created["id"] in {row["id"] for row in own}


def test_another_tenants_item_is_404_not_403(client):
    """Fetching someone else's item by id reveals nothing.

    403 would confirm the id exists, which turns this route into a way of
    counting how much other people have.
    """
    created = client.post(
        "/api/items", headers=headers(MEMBER_KEY), json={"title": "Not yours"}
    ).json()

    response = client.get(f"/api/items/{created['id']}", headers=headers(OTHER_KEY))
    assert response.status_code == 404


def test_another_tenants_item_cannot_be_modified(client):
    """Isolation covers writes, not only reads."""
    created = client.post(
        "/api/items", headers=headers(MEMBER_KEY), json={"title": "Original title"}
    ).json()

    response = client.patch(
        f"/api/items/{created['id']}",
        headers=headers(OTHER_KEY),
        json={"title": "Hijacked"},
    )
    assert response.status_code == 404

    unchanged = client.get(
        f"/api/items/{created['id']}", headers=headers(MEMBER_KEY)
    ).json()
    assert unchanged["title"] == "Original title"


def test_admin_role_does_not_cross_tenants(client):
    """A higher role grants more operations, not other people's data.

    Worth stating explicitly, because the obvious mistake when adding an
    admin role is to let it see everything. Admin here means "may perform
    administrative operations on their own tenant", and the two axes —
    what you may do, and whose rows you see — stay independent.
    """
    created = client.post(
        "/api/items", headers=headers(MEMBER_KEY), json={"title": "Member's own"}
    ).json()

    assert client.get(
        f"/api/items/{created['id']}", headers=headers(ADMIN_KEY)
    ).status_code == 404


# ---------------------------------------------------------------------------
# Response headers
# ---------------------------------------------------------------------------


def test_security_headers_are_present(client):
    """Every response carries the hardening headers, including errors."""
    for response in (
        client.get("/api/health"),
        client.get("/api/items", headers=headers(MEMBER_KEY)),
        client.get("/api/items"),  # 401
    ):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert "default-src 'none'" in response.headers["content-security-policy"]


def test_server_header_does_not_leak_a_version(client):
    """uvicorn's own Server header names the version it is running."""
    server = client.get("/api/health").headers.get("server", "")
    assert server == "Nexus"
    assert "uvicorn" not in server.lower()


def test_hsts_is_not_sent_over_plain_http(client):
    """Setting HSTS on an HTTP response is useless and, on localhost, harmful.

    A browser that receives it pins localhost to HTTPS for a year, which
    breaks every later plain-HTTP run long after the header is removed.
    """
    assert "strict-transport-security" not in client.get("/api/health").headers


def test_request_id_is_returned(client):
    """Every response carries a correlation id, for tracing one request."""
    response = client.get("/api/health")
    assert response.headers.get("x-request-id")
