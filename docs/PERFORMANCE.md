# Performance

How speed was measured, what was found, and what to set on a real server. Numbers come from a scratch database holding 30,000 employees
(3 companies), 30,000 applications, 15,000 policies, 9,000 claims, 90,000 deduction lines and 100,000 audit entries, on a 2 core test machine
that also ran the load generator. Compare the numbers with each other, not with your hardware.

## Page timings (median of 5, including the framework)
| Page | Before | After | Why |
| --- | --- | --- | --- |
| Audit log | 1013 ms | 8 ms | Every view re-read all 100,000 entries to verify the hash chain |
| Account list | 296 ms | 20 ms | Loaded all 30,000 employee accounts into memory to filter them |
| Underwriting claims queue | 41 ms | 18 ms | Full scan, now `claims_queue_idx` |
| Underwriting applications queue | 37 ms | 28 ms | Now `applications_queue_idx` (85 ms to 2 ms when most applications are pending) |
| HR enrollments | 46 ms | 22 ms | Same index family |
| Employee's own pages | 8 to 12 ms | 5 to 11 ms | `users_person_idx`, `claims_employment_idx` |

Indexes were added only after `EXPLAIN ANALYZE` showed a full scan on a query a page runs (migration 0013). Foreign keys that no page
filters on were left alone.

## The audit chain
The page used to verify the entire chain each time. Now rows are streamed (flat memory), the whole chain is verified at most once every
`AUDIT_FULL_VERIFY_SECONDS` (default 300) and only entries added since are verified in between. The trade: someone with direct database
access who edits an old entry is reported within that interval, not at the next page view. Set the value to `0` to verify on every view.

## Concurrency
One uvicorn process served about 230 requests per second to one user but only about 80 to ten users at once, because requests contend for
a single interpreter. More worker processes fixed that:

| Workers | 10 concurrent users, `GET /api/me` |
| --- | --- |
| 1 | about 80 req/s |
| 2 | about 140 to 160 req/s |
| 4 | 150 to 330 req/s (the test machine has 2 cores, so this was noisy) |

Things that did **not** help and were left out: turning cheap dependencies into async functions (no measurable change) and shortening
Python's thread switch interval (inconsistent).

### Settings
* `WEB_CONCURRENCY`: worker processes, about the number of CPU cores. The image sets 2.
* `DB_POOL_MAX` (default 20): connections per worker. **Workers times this must stay under Postgres `max_connections`** (100 by default);
  a test enforces it for the image defaults.
* Rate limits are counted per worker, so the effective per-IP limit can reach the configured value times the number of workers.
* Sign-in is deliberately slow (bcrypt cost 12, about a quarter of a second of CPU). A burst of simultaneous sign-ins at 8 am is the first
  thing to size workers for.

## Sizing for 5,000 users
**This is an estimate worked out from the measurements above, not a test.** Nothing here has been run at 5,000 users. Repeat the load check at the target size before go-live (last section).

"5,000 users at once" can mean 5,000 people signed in, or 5,000 requests in the same instant. The first is realistic; for the second, no
single server setup avoids queueing. The numbers below assume the first: each person opens a page about every 10 seconds, and a page makes about
three API calls (the home page loads `me`, the catalogue and the policies). That is about **1,500 requests per second** at the peak.

| What | Measured (2 core test machine, load generator on the same machine) | At 5,000 users |
| --- | --- | --- |
| Signed-in requests per worker | about 70 to 80 per second | about 20 workers on 20 cores for 1,500 per second. Faster, dedicated cores need fewer: measure on yours |
| Sign-ins per worker (bcrypt cost 12) | about 6 per second | 5,000 sign-ins in 5 minutes is 17 per second (3 busy workers). In 1 minute it is 83 per second (14 workers). SAML single sign-on skips bcrypt entirely |
| Database connections | each worker holds up to `DB_POOL_MAX` (20) | 20 workers x 20 = 400, far above Postgres's default `max_connections` of 100 |

What to set for that size:
* **`WEB_CONCURRENCY`** near the number of cores, or run several smaller servers behind nginx. Each request holds a connection for only a few
  milliseconds, so a pool of **`DB_POOL_MAX=8`** per worker is plenty. Then set Postgres **`max_connections`** to at least
  `workers x DB_POOL_MAX + 20` (20 x 8 + 20 = 180), or put PgBouncer in front. The image test only checks the default of 2 workers x 20.
* **Rate limits, the likeliest thing to hurt first.** Limits are counted per client address. If employees reach the app from one office
  address, then 5,000 people share one limit: the default `RATE_LIMIT_PER_IP=2000` a minute (and `AUTH_RATE_LIMIT_PER_IP=60` for sign-in) would answer most of them with
  429. Raise both (the ceilings are 1,000,000 and 100,000), or do per-person limiting in nginx. Check `TRUSTED_PROXIES` so the address seen
  is the real client and not nginx.
* **Load shedding.** Without a cap, a surge queues inside the server and every request waits. Setting `UVICORN_LIMIT_CONCURRENCY` (uvicorn reads
  any option from an `UVICORN_` variable) makes it answer 503 straight away above that many requests in flight, and the app already answers 503 when no database
  connection frees up within 10 seconds. The cap applies to each worker process. A starting point is about 100 (a worker runs 40 request threads), to tune from the load check.
* **The 8 am sign-in burst** is the first thing to break: at 6 per second per worker, a few hundred people signing in together wait
  tens of seconds (the 40 user result in `docs/LOAD_RESULT.md` shows 6 seconds at the median). Spread sign-ins with the single sign-on login, or add workers.

## Repeating the measurements
`scripts/load_check.py` (concurrent users against a running server) and `EXPLAIN ANALYZE` on the statements in the repositories.
