"""
API boundary — security response headers.

A browser decides how much it is willing to do with a response partly from
the headers that come with it. These are defence in depth: the API already
returns only JSON and takes no user-supplied markup, so none of them is
load-bearing on its own. They matter because they hold even if a later
change introduces a mistake the header would otherwise have been needed
for — which is the point of defence in depth.

Each header and the reason it is set:

X-Content-Type-Options: nosniff
    Stops a browser from guessing a response is HTML when the server said
    JSON. Without it, a stored item title could in principle be served
    back and executed as markup if a response were ever mislabelled.

X-Frame-Options: DENY
    No Nexus response may be framed by another site, which removes
    clickjacking: an attacker cannot overlay an invisible Nexus page on
    their own and capture clicks meant for their interface.

Referrer-Policy: no-referrer
    A Nexus URL can contain an item identifier. Without this, following a
    link out of the app would hand that identifier to the destination in
    the Referer header.

Content-Security-Policy: default-src 'none'; frame-ancestors 'none'
    The API serves data, never a document, so nothing it returns should be
    able to load anything at all. The policy is this strict precisely
    because it costs nothing here; the front end, which does load scripts
    and styles, is served separately and needs its own.

Strict-Transport-Security
    Sent only when the request arrived over HTTPS. Setting it on a plain
    HTTP response has no effect by specification, and setting it during
    local development would pin a developer's browser to HTTPS for
    localhost and break the next plain-HTTP run — a problem that persists
    long after the header is removed. Supabase terminates TLS for database
    traffic already; this covers the API itself once deployed.

Server
    Overwritten rather than removed, because uvicorn sets its own and the
    version number tells an attacker which published vulnerabilities are
    worth trying.
"""

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

STATIC_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Server": "Nexus",
}

HSTS = "max-age=31536000; includeSubDomains"


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attaches the headers above to every response, including errors."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers.update(STATIC_HEADERS)

        # x-forwarded-proto is what a load balancer sets when it terminates
        # TLS and forwards the request over plain HTTP internally, so the
        # scheme on the request object alone would read "http" behind one.
        forwarded = request.headers.get("x-forwarded-proto", "")
        if request.url.scheme == "https" or forwarded == "https":
            response.headers["Strict-Transport-Security"] = HSTS

        return response
