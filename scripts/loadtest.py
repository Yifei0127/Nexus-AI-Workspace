#!/usr/bin/env python3
"""
Nexus — load measurement.

Produces the numbers quoted in the Version 10 scalability section. Three
things are measured, each chosen because a claim in that section depends
on it:

1.  Read throughput and latency under concurrency. The claim is that the
    API is stateless and can be scaled by running more instances; the
    first thing to know is what one instance does.

2.  The cost of the security layer. Authentication, the role check, the
    rate limiter and the header middleware all run on every request. If
    they were expensive, the honest thing would be to say so.

3.  The effect of the response cache on a question that fans out to
    several plugins, which is the slow path and the one worth caching.

Measured over the test client rather than a real socket, so the figures
exclude network time and are a measure of the application, not of the
machine's TCP stack. That makes them useful for comparing one version of
the code with another, and not useful as a prediction of what a deployed
instance serves over the internet. Both the usefulness and the limit are
stated in the documentation rather than left for a reader to infer.

    python scripts/loadtest.py
"""

from __future__ import annotations

import os
import statistics
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_TEMP = tempfile.mkdtemp(prefix="nexus-load-")
os.environ["NEXUS_DB_BACKEND"] = "sqlite"
os.environ["NEXUS_SQLITE_PATH"] = str(Path(_TEMP) / "load.db")

AUTH_KEY = "load-member-key-eeeeeeeeeee"
os.environ["NEXUS_API_KEYS"] = f"member:load@nexus.demo:{AUTH_KEY}"

from cryptography.fernet import Fernet  # noqa: E402

os.environ.setdefault("NEXUS_ENCRYPTION_KEY", Fernet.generate_key().decode())

# High enough not to interfere: this measures throughput, not throttling.
os.environ["NEXUS_RATE_LIMIT_MEMBER"] = "1000000"

import logging  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from backend.main import app  # noqa: E402

logging.getLogger("nexus.api").setLevel(logging.ERROR)
logging.getLogger("nexus.ratelimit").setLevel(logging.ERROR)

REQUESTS = 400
WORKERS = 8
SEED_ITEMS = 150


def summarise(name: str, durations_ms: list[float], wall_seconds: float) -> None:
    """Print one row of results.

    Reports the median and the 95th percentile rather than the mean. A
    mean hides the tail, and the tail is what a user actually notices: a
    request that takes four times as long as the median is the one they
    complain about.
    """
    ordered = sorted(durations_ms)
    p95 = ordered[int(len(ordered) * 0.95) - 1]
    print(
        f"  {name:<34} "
        f"{len(durations_ms) / wall_seconds:>8.0f} req/s   "
        f"median {statistics.median(ordered):>6.2f} ms   "
        f"p95 {p95:>6.2f} ms   "
        f"max {ordered[-1]:>6.2f} ms"
    )


def run(client, path: str, headers: dict[str, str], count: int, workers: int):
    """Fire `count` GETs across `workers` threads, timing each one."""
    durations: list[float] = []

    def one(_):
        start = time.perf_counter()
        response = client.get(path, headers=headers)
        elapsed = (time.perf_counter() - start) * 1000
        return elapsed, response.status_code

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(one, range(count)))
    wall = time.perf_counter() - started

    codes = {code for _, code in results}
    durations = [elapsed for elapsed, _ in results]
    return durations, wall, codes


def main() -> int:
    print("Nexus — Version 10 load measurement")
    print(f"{REQUESTS} requests, {WORKERS} concurrent workers, SQLite backend\n")

    headers = {"X-API-Key": AUTH_KEY}

    with TestClient(app) as client:
        # Seed enough rows that a list query does real work rather than
        # returning an empty set.
        for n in range(SEED_ITEMS):
            client.post(
                "/api/items",
                headers=headers,
                json={
                    "title": f"Seeded item {n}",
                    "priority": ["high", "medium", "low"][n % 3],
                },
            )
        print(f"Seeded {SEED_ITEMS} items.\n")

        print("Read path")
        durations, wall, codes = run(client, "/api/health", {}, REQUESTS, WORKERS)
        assert codes == {200}, codes
        summarise("health (no auth, no database)", durations, wall)

        durations, wall, codes = run(
            client, "/api/items?limit=100", headers, REQUESTS, WORKERS
        )
        assert codes == {200}, codes
        summarise("list 100 items (full security path)", durations, wall)

        durations, wall, codes = run(
            client, "/api/items/1", headers, REQUESTS, WORKERS
        )
        assert codes == {200}, codes
        summarise("fetch one item", durations, wall)

        print("\nRefusals — a rejected request must be cheap")
        durations, wall, codes = run(client, "/api/items", {}, REQUESTS, WORKERS)
        assert codes == {401}, codes
        summarise("unauthenticated (401)", durations, wall)

        durations, wall, codes = run(
            client, "/api/items", {"X-API-Key": "wrong"}, REQUESTS, WORKERS
        )
        assert codes == {403}, codes
        summarise("invalid key (403)", durations, wall)

        print("\nCache — the plugin fan-out path")
        client.post("/api/cache/clear", headers=headers)
        # The member key cannot clear the cache; that is admin. Measure the
        # cold and warm ask instead, which is what the cache affects.
        cold_start = time.perf_counter()
        client.post(
            "/api/ask",
            headers=headers,
            json={"question": "What is due this week?", "today": "2026-12-08"},
        )
        cold = (time.perf_counter() - cold_start) * 1000

        warm_times = []
        for _ in range(5):
            started = time.perf_counter()
            client.post(
                "/api/ask",
                headers=headers,
                json={"question": "What is due this week?", "today": "2026-12-08"},
            )
            warm_times.append((time.perf_counter() - started) * 1000)
        warm = statistics.median(warm_times)

        print(f"  {'ask — first call (cold)':<34} {cold:>8.1f} ms")
        print(f"  {'ask — repeat call (warm)':<34} {warm:>8.1f} ms")
        if cold > 0:
            print(f"  {'cache effect':<34} {(1 - warm / cold) * 100:>7.0f}% faster")

    print(
        "\nMeasured through the ASGI test client, so network time is excluded. "
        "\nUse these to compare versions of the code, not to predict deployed "
        "throughput."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
