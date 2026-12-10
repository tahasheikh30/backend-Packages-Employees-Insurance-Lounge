# Week 6: security pass and load check

How to repeat everything here is at the end. Results of the last run are in `SECURITY_PASS_RESULT.md` and `LOAD_RESULT.md`.

## What was run, and what it found

| Check | Result |
|---|---|
| Dependency audit (`pip-audit`) | One finding: `lxml 5.4.0` (pulled in by SAML signature checking) had a known vulnerability. Upgraded to 6.1.0, SAML tests still pass. Clean after. |
| Static (`bandit -ll`, ruff, mypy strict on domain/core/config/middleware, import-linter) | Clean. |
| Scripted access-control pass against a live server (`scripts/security_pass.py`) | All checks pass. See below. |
| Load check (`scripts/load_check.py`) | **Found a real defect**, fixed. See below. |
| OWASP ZAP (API scan) and nuclei | Run in GitHub Actions (`.github/workflows/dast.yml`, manual and weekly) against a throwaway copy of the API. First run: ZAP flagged a 5xx on the switched-off SAP endpoints and a missing Cross-Origin-Resource-Policy header; both fixed. Latest run: **120 ZAP rules pass, 0 warnings, 0 failures; nuclei 0 findings.** Only informational notes remain (expected 4xx answers to ZAP's probes, `no-store` caching, a session-style response). |
| End-to-end browser tests | **Not run.** They need the frontend, which does not exist yet. |

### The live access-control pass (65 checks)
It seeds two companies and one account per role, mints a session for each, and attacks the running HTTP server:
* **Every protected endpoint as every role** (anonymous, employee, company HR, group admin, underwriter, super admin), plus company HR against the other company's id: anonymous gets 401, a role without the permission gets 403, a role with it is never refused, nothing returns 5xx.
* **Cross-company**: HR of one company never sees, edits or offboards another company's people, and the other company's data is unchanged afterwards.
* **Tokens**: `alg=none`, wrong secret, expired, unknown user, stale fingerprint, missing claims, tampered, oversized, wrong scheme, empty header are all 401. A token dies the moment the account is deactivated or after logout.
* **Headers and CORS**: security headers on success, 401, 404, 422 and 405 answers; no server banner; a foreign or `null` origin gets no CORS permission; no wildcard.
* **Hostile input**: NUL bytes, 2 MB body (413), 5,000-deep JSON, huge numbers, invalid UTF-8, wrong content type, traversal, 20 KB URL, SQL and script text: always a clean 4xx, never a 5xx, and no trace, SQL or file path in any answer.
* **SAP surface** (when configured): garbage or oversized SAML answer redirects to an error with no code; a guessed code is refused; an employee cannot use a password.
* **Audit chain** still verifies after all of the above.
* **Lockout**: unknown user, wrong password and locked account give identical answers; locking one account does not lock another.
* **Rate limit**: the auth endpoints return 429 with Retry-After.

### Defect found by the load check, and fixed
With 20 concurrent users, about 60 percent of authenticated requests returned **500**. The database pool holds a fixed number of connections and raised immediately when more requests arrived than connections (the server runs up to 40 request threads). Also, an unexpected error was swallowed with **no log at all**.

Fixed (`tests/test_pool_and_errors.py` written first):
* Requests now **wait their turn** for a connection (up to 10 seconds) and get a clean **503 "busy"** if the wait runs out. Slots can never leak.
* The pool size is now a setting, `DB_POOL_MAX` (default 20, range 2 to 100). Keep workers x pool size under PostgreSQL's `max_connections`.
* Every unexpected error is now logged under `lounge.error` with the error type, file and line, method and path only. Never the query string, body or exception text.

After the fix: zero errors at 10 users and at 40 users. At 10 users every scenario meets p95 under 400 ms. At 40 users (twice the pool) requests queue and p95 is about one second; no request failed.

## Things to know for the pilot (not fixed by code)
* **Run 2 to 4 workers**, not one. The Dockerfile ships one. One worker on a 2-core machine tops out near 50 to 60 authenticated requests per second. Note that the rate limiter is in memory **per worker**, so the effective limit is the setting times the number of workers; set limits with that in mind or move limiting to nginx.
* **The rate limiter trusts the proxy's `X-Forwarded-For`** (`TRUSTED_PROXIES`). Keep the app bound to 127.0.0.1 behind nginx, which must add the real client address, or a client could dodge the limit by inventing the header.
* **Login is slow by design** (bcrypt cost 12, roughly a quarter second of CPU each). Many people signing in at the same instant will queue. Employees sign in through SAP, so this mostly affects staff.
* **Not covered**: a real penetration test, browser-level tests, and a live SAP tenant. The ZAP scan is **unauthenticated**: most of the API answers 401 to it, so it exercises the public surface, headers and error handling but not the signed-in endpoints (those are covered by the scripted access-control pass). An authenticated ZAP scan against staging is the next step.

## Repeat it
1. Scratch database whose name contains `test` or `scratch`; set the app's usual settings and `DATABASE_URL` to it; `alembic upgrade head`.
2. Start the server: `uvicorn app.main:app --port 8000`. For the load check raise `RATE_LIMIT_PER_IP` and `AUTH_RATE_LIMIT_PER_IP` first, or the limiter answers 429.
3. `python scripts/security_pass.py --base-url http://127.0.0.1:8000 --out docs/SECURITY_PASS_RESULT.md`
4. Use a fresh scratch database, then `python scripts/load_check.py --base-url http://127.0.0.1:8000 --users 10 --seconds 15`.
Both scripts refuse to run against any other database and exit non-zero on failure.
