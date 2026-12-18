"""
API boundary — request logging.

Writes one line per request: method, path, status, duration, and a short
request id. The id is also returned to the caller in the X-Request-ID
header, so a user reporting a failure can quote a value that appears in
the log.

Logs go to the console and to logs/nexus-api.log. Query strings are
recorded but request bodies are not, because a body may carry an API key
or a token and a log file is not a safe place for either.
"""

import logging
import time
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

LOG_DIR = Path(__file__).resolve().parents[2] / "logs"
LOG_FILE = LOG_DIR / "nexus-api.log"

logger = logging.getLogger("nexus.api")


def configure_logging(level: int = logging.INFO) -> None:
    """Set up console and rotating file handlers.

    The file rotates at 1 MB and keeps three backups, so a long-running
    server cannot fill the disk. Called once at application startup;
    guarded so repeated calls do not stack duplicate handlers.
    """
    if logger.handlers:
        return

    LOG_DIR.mkdir(exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console = logging.StreamHandler()
    console.setFormatter(formatter)

    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)

    logger.setLevel(level)
    logger.addHandler(console)
    logger.addHandler(file_handler)

    # The security logger shares the same handlers so rejected requests
    # land in the same file as the traffic they relate to.
    security_logger = logging.getLogger("nexus.security")
    security_logger.setLevel(level)
    security_logger.addHandler(console)
    security_logger.addHandler(file_handler)


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Logs every request and attaches a request id to the response."""

    async def dispatch(self, request: Request, call_next):
        request_id = uuid.uuid4().hex[:8]
        started = time.perf_counter()

        try:
            response = await call_next(request)
        except Exception:
            # An unhandled error must still be logged before it propagates,
            # otherwise the only trace is a stack trace with no request
            # context attached to it.
            duration_ms = int((time.perf_counter() - started) * 1000)
            logger.exception(
                "%s %s %s -> 500 in %dms",
                request_id, request.method, request.url.path, duration_ms,
            )
            raise

        duration_ms = int((time.perf_counter() - started) * 1000)
        query = f"?{request.url.query}" if request.url.query else ""

        # 5xx is our fault, 4xx is the caller's; both deserve more
        # attention than a successful request.
        if response.status_code >= 500:
            level = logging.ERROR
        elif response.status_code >= 400:
            level = logging.WARNING
        else:
            level = logging.INFO

        logger.log(
            level,
            "%s %s %s%s -> %d in %dms",
            request_id, request.method, request.url.path, query,
            response.status_code, duration_ms,
        )

        response.headers["X-Request-ID"] = request_id
        return response
