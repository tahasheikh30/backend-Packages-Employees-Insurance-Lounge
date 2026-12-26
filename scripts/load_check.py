"""Load check against a RUNNING server (week 6): latency percentiles and error rate under concurrency.

    python scripts/load_check.py --base-url http://127.0.0.1:8000 --users 20 --seconds 15 --out docs/LOAD_RESULT.md

Seeds its own accounts (prefix "ld") in the database named by DATABASE_URL, which must contain "test" or "scratch".
Pass bars (override with flags): error rate 0%, p95 under 400 ms, p99 under 1000 ms on every scenario.
The rate limiters would answer 429 under this load, so run the server with a high RATE_LIMIT_PER_IP.
"""
from __future__ import annotations

import argparse
import os
import statistics
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import httpx  # noqa: E402
import psycopg2  # noqa: E402
from security_pass import seed, token_for  # noqa: E402

from app.config import Settings  # noqa: E402
from app.container import build_container  # noqa: E402


def run_scenario(base: str, method: str, path: str, headers: dict, users: int, seconds: float, json_body=None,
                 expect: frozenset[int] | None = None) -> dict:
    lat: list[float] = []
    errors = 0
    lock = threading.Lock()
    stop = time.monotonic() + seconds

    def worker() -> None:
        nonlocal errors
        with httpx.Client(base_url=base, timeout=30, headers=headers) as client:
            while time.monotonic() < stop:
                t0 = time.perf_counter()
                try:
                    resp = client.request(method, path, json=json_body)
                    ok = resp.status_code in expect if expect else resp.status_code < 400
                except httpx.HTTPError:
                    ok = False
                dt = (time.perf_counter() - t0) * 1000
                with lock:
                    lat.append(dt)
                    errors += 0 if ok else 1

    threads = [threading.Thread(target=worker) for _ in range(users)]
    started = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    took = time.monotonic() - started
    lat.sort()
    q = lambda p: lat[min(len(lat) - 1, int(len(lat) * p))] if lat else 0.0  # noqa: E731
    return {"path": f"{method} {path}", "requests": len(lat), "rps": len(lat) / took, "errors": errors,
            "p50": q(0.50), "p95": q(0.95), "p99": q(0.99), "mean": statistics.fmean(lat) if lat else 0.0}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--users", type=int, default=20)
    ap.add_argument("--seconds", type=float, default=15)
    ap.add_argument("--p95-ms", type=float, default=400)
    ap.add_argument("--p99-ms", type=float, default=1000)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    s = Settings.from_env(os.environ)
    name = urlparse(s.database_url).path.lstrip("/")
    if "test" not in name and "scratch" not in name:
        print(f"Refusing to run against database {name!r}")
        return 2
    c = build_container(s)
    conn = psycopg2.connect(s.database_url)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SET app.access = 'all'")          # seeding writes every account's rows: see migration 0031
    a, _b, ids = seed(conn, c, prefix="ld")
    h = {k: {"Authorization": f"Bearer {token_for(c, v[0] if isinstance(v, tuple) else v)}"} for k, v in ids.items()}
    scenarios = [
        ("GET", "/api/health", {}, None),
        ("GET", "/api/me", h["emp_a"], None),
        ("GET", "/api/catalogue/products", h["emp_a"], None),
        ("GET", f"/api/companies/{a}/employments", h["hr_a"], None),
        ("GET", "/api/me/employments", h["emp_a"], None),
        ("POST", "/api/auth/login", {}, {"identifier": "nobody", "password": "Wrong-pw-123"}),   # refused on purpose: 401 is the right answer
    ]
    results = [run_scenario(args.base_url, m, p, hd, args.users, args.seconds, body, frozenset({401, 429}) if p.endswith("/login") else None) for m, p, hd, body in scenarios]
    lines = ["# Load check", "", f"{args.users} concurrent users, {args.seconds:.0f} s per scenario, against `{args.base_url}`.", "",
             "| Scenario | Requests | Req/s | Errors | p50 ms | p95 ms | p99 ms | Verdict |", "|---|---|---|---|---|---|---|---|"]
    failed = False
    for r in results:
        limited = r["path"].endswith("/api/auth/login")
        ok = r["errors"] == 0 and r["p95"] <= args.p95_ms and r["p99"] <= args.p99_ms
        if limited:        # bcrypt at cost 12 is slow on purpose: latency is reported, only a 5xx or a dropped request fails it
            ok = r["errors"] == 0
        failed |= not ok
        lines.append(f"| {r['path']} | {r['requests']} | {r['rps']:.0f} | {r['errors']} | {r['p50']:.0f} | {r['p95']:.0f} | {r['p99']:.0f} | {'pass' if ok else 'FAIL'} |")
    out = "\n".join(lines)
    print(out)
    if args.out:
        Path(args.out).write_text(out + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
