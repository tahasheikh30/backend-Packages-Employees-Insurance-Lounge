"""Many signed-in people at once, each opening a page every few seconds, against a RUNNING server.

    python scripts/simulate_users.py --users 5000 --think 10 --seconds 60

A page is the three calls the home screen makes (me, catalogue, policies). `--think` is the pause between pages, so 5,000 users
with a 10 second pause is about 1,500 requests a second. Seeds its own accounts in the database named by DATABASE_URL (must contain
"test" or "scratch"). Run the server with high RATE_LIMIT_PER_IP: one load generator is one address.
The generator shares your machine's CPU, so for a real answer run it from a second machine. Exit code 1 if any request failed.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import random
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import psycopg2  # noqa: E402
from security_pass import seed, token_for  # noqa: E402

from app.config import Settings  # noqa: E402
from app.container import build_container  # noqa: E402

PAGE = ("/api/me", "/api/catalogue/products", "/api/policies")


async def get(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, request: bytes) -> int | str:
    """One keep-alive HTTP/1.1 GET with the bare minimum of parsing, so the generator costs far less CPU than the server it tests."""
    writer.write(request)
    head = await reader.readuntil(b"\r\n\r\n")
    code = int(head[9:12])
    length = 0
    for line in head.split(b"\r\n"):
        if line[:15].lower() == b"content-length:":
            length = int(line[15:])
    if length:
        await reader.readexactly(length)
    return code


class Link:
    """One person's keep-alive connection. The server closes one left idle for 5 s, so like a browser it opens another and retries once."""

    def __init__(self, host: str, port: int, status: Counter) -> None:
        self.host, self.port, self.status = host, port, status
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None

    async def connect(self) -> bool:
        try:
            self.reader, self.writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), 30)
            return True
        except (OSError, TimeoutError):
            self.status["connect_failed"] += 1
            return False

    async def fetch(self, request: bytes) -> int | str:
        code: int | str = "no_connection"
        for attempt in (0, 1):
            try:
                assert self.reader and self.writer
                return await asyncio.wait_for(get(self.reader, self.writer, request), 60)
            except (OSError, asyncio.IncompleteReadError, TimeoutError) as exc:
                code = type(exc).__name__
                if self.writer:
                    self.writer.close()
                if attempt == 1 or not await self.connect():
                    break
        return code

    def close(self) -> None:
        if self.writer:
            self.writer.close()


async def person(host: str, port: int, token: str, think: float, stop: float, lat: list, status: Counter) -> None:
    await asyncio.sleep(random.uniform(0, think))             # noqa: S311  people do not arrive in the same millisecond
    requests = [f"GET {path} HTTP/1.1\r\nHost: {host}\r\nAuthorization: Bearer {token}\r\n\r\n".encode() for path in PAGE]
    link = Link(host, port, status)
    if not await link.connect():
        return
    try:
        while time.monotonic() < stop:
            for request in requests:
                t0 = time.perf_counter()
                code = await link.fetch(request)
                lat.append((time.perf_counter() - t0) * 1000)
                status[code] += 1
                if isinstance(code, str):
                    return
            await asyncio.sleep(random.uniform(0.5 * think, 1.5 * think))  # noqa: S311
    finally:
        link.close()


async def run(base: str, users: int, think: float, seconds: float, tokens: list[str]) -> int:
    url = urlparse(base)
    lat: list[float] = []
    status: Counter = Counter()
    stop = time.monotonic() + seconds
    started = time.monotonic()
    await asyncio.gather(*(person(url.hostname or "127.0.0.1", url.port or 80, tokens[i % len(tokens)], think, stop, lat, status)
                           for i in range(users)))
    took = time.monotonic() - started
    lat.sort()
    q = lambda p: lat[min(len(lat) - 1, int(len(lat) * p))] if lat else 0.0  # noqa: E731
    bad = sum(n for c, n in status.items() if c != 200)
    print(f"{users} users, think {think:g}s, {took:.0f}s: {len(lat)} requests, {len(lat) / took:.0f}/s, failed {bad}")  # noqa: T201
    print(f"latency ms: p50 {q(.5):.0f}  p95 {q(.95):.0f}  p99 {q(.99):.0f}  mean {statistics.fmean(lat) if lat else 0:.0f}")  # noqa: T201
    print("status:", dict(status))  # noqa: T201
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--users", type=int, default=500)
    ap.add_argument("--think", type=float, default=10)
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--accounts", type=int, default=20, help="distinct signed-in accounts to spread the users over")
    args = ap.parse_args()
    s = Settings.from_env(os.environ)
    name = urlparse(s.database_url).path.lstrip("/")
    if "test" not in name and "scratch" not in name:
        print(f"Refusing to run against database {name!r}")  # noqa: T201
        return 2
    c = build_container(s)
    conn = psycopg2.connect(s.database_url)
    conn.autocommit = True
    with conn.cursor() as cur:       # reuse the accounts a previous run (or load_check.py) made; seed only when there are none
        cur.execute("SELECT id FROM users WHERE kind='employee' AND username LIKE 'ld%%' ORDER BY username LIMIT 1")
        row = cur.fetchone()
    uid = row[0] if row else (lambda ids: ids["emp_a"][0] if isinstance(ids["emp_a"], tuple) else ids["emp_a"])(seed(conn, c, prefix="ld")[2])
    tokens = [token_for(c, uid)] * max(1, args.accounts)
    return asyncio.run(run(args.base_url, args.users, args.think, args.seconds, tokens))


if __name__ == "__main__":
    sys.exit(main())
