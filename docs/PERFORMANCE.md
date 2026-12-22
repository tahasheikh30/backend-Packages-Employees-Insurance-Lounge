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
### The finding that mattered: the database pool closed connections
Under load, one user got about 250 requests a second but four users together only about 100, and it got no better with more workers.
The cause was the connection pool: psycopg2's pool closes a returned connection whenever more than `minconn` (1) are idle, so with
concurrent requests nearly every request opened a brand new connection to Postgres. The pool is now our own (`app/core/database.py`): a
connection is opened when first needed and then kept, and one left in a half-finished transaction or closed is never handed on.

Same 2 core machine, load generator on it, one worker, `GET /api/me`:

| Concurrent users | Before | After |
| --- | --- | --- |
| 1 | about 250 req/s | about 280 req/s |
| 4 | about 100 req/s | about 390 req/s |
| 16 | about 84 req/s | about 420 req/s |
| 64 | about 75 req/s | about 440 req/s |
| 256 | about 74 req/s | about 440 req/s (median wait 0.5 s) |

`docs/LOAD_RESULT.md` has the page by page result. Throughput now stays flat as users are added instead of collapsing, so capacity grows
with worker processes and cores.

Things that did **not** help and were left out: turning cheap dependencies into async functions (no measurable change, measured again
after the pool fix), the size of the pool (8, 20 and 40 made no difference while connections were being reopened) and shortening Python's thread switch interval.

### Settings
* `WEB_CONCURRENCY`: worker processes, about the number of CPU cores. The image sets 2.
* `DB_POOL_MAX` (default 20): connections per worker. **Workers times this must stay under Postgres `max_connections`** (100 by default);
  a test enforces it for the image defaults.
* `DB_STATEMENT_TIMEOUT_MS` (default 30000, 0 turns it off): a query running longer is cancelled, so one bad query cannot hold a pooled connection. Emails are sent with no transaction open. Idle connections are also tested after 30 seconds, so a database restart costs no failed request, and a transaction left open for over a minute is ended by the database.
* `/api/health` says the process is up; `/api/ready` also checks the database (503 when it cannot answer). Point load balancers at `/api/ready`; container restarts should depend on `/api/health` only, so a busy database never gets healthy containers killed.
* Rate limits are counted per worker, so the effective per-IP limit can reach the configured value times the number of workers.
* Sign-in is deliberately slow (bcrypt cost 12, about a quarter of a second of CPU). A burst of simultaneous sign-ins at 8 am is the first
  thing to size workers for.
* The browser keeps the catalogue (products, plans, icons) for a minute instead of fetching it on every page. Any change the person
  makes empties it, and it is kept per account.

## Sizing for 5,000 users
**This is worked out from measurements on a small machine, not a test at 5,000 users on real hardware.** `scripts/simulate_users.py` can
do that test (below). On the 2 core test machine, with the load generator on the same cores, 5,000 connected people each opening a page
every 20 seconds (about 750 requests a second asked for) got **no failed request, no dropped connection and no 5xx**; the server
answered about 260 a second at the time, so people waited several seconds. That is the machine running out of cores, not an error path.

"5,000 users at once" can mean 5,000 people signed in, or 5,000 requests in the same instant. The first is realistic; for the second, no
single server setup avoids queueing. The numbers below assume the first: each person opens a page about every 10 seconds, and a page makes about
three API calls (the home page loads `me`, the catalogue and the policies). That is about **1,500 requests per second** at the peak.

| What | Measured (2 core test machine, load generator on the same machine) | At 5,000 users |
| --- | --- | --- |
| Signed-in requests per worker | about 400 per second (was 70 to 80 before the pool fix) | about 4 to 6 dedicated cores for 1,500 per second, with headroom. Measure on yours |
| Sign-ins per worker (bcrypt cost 12) | about 6 per second | 5,000 sign-ins in 5 minutes is 17 per second (3 busy workers). In 1 minute it is 83 per second (14 workers). SAML single sign-on skips bcrypt entirely |
| Database connections | each worker keeps up to `DB_POOL_MAX` open | 8 workers x 8 = 64, under Postgres's default `max_connections` of 100 |

What to set for that size:
* **`WEB_CONCURRENCY`** near the number of cores (for example 8 on an 8 core server), or several smaller servers behind nginx. Each request
  holds a connection for only a few milliseconds, so **`DB_POOL_MAX=8`** per worker is plenty. Then set Postgres **`max_connections`** to at least
  `workers x DB_POOL_MAX + 20` (8 x 8 + 20 = 84), or put PgBouncer in front. The image test only checks the default of 2 workers x 20.
* **Rate limits, the likeliest thing to hurt first.** Limits are counted per client address. If employees reach the app from one office
  address, then 5,000 people share one limit: the default `RATE_LIMIT_PER_IP=2000` a minute (and `AUTH_RATE_LIMIT_PER_IP=60` for sign-in) would answer most of them with
  429. Raise both (the ceilings are 1,000,000 and 100,000), or do per-person limiting in nginx. Check `TRUSTED_PROXIES` so the address seen
  is the real client and not nginx.
* **Load shedding.** Without a cap, a surge queues inside the server and every request waits. Setting `UVICORN_LIMIT_CONCURRENCY` (uvicorn reads
  any option from an `UVICORN_` variable) makes it answer 503 straight away above that many requests in flight, and the app already answers 503 when no database
  connection frees up within 10 seconds. The cap applies to each worker process. A starting point is about 100 (a worker runs 40 request threads), to tune from the load check.
* **Idle connections.** The server closes a connection left idle for 5 seconds; browsers reconnect without the person noticing. Put nginx in front
  with keep-alive to the browsers so this costs little.
* **The 8 am sign-in burst** is the first thing to break: at 6 per second per worker, a few hundred people signing in together wait
  tens of seconds. Spread sign-ins with the single sign-on login, or add workers.

## Repeating the measurements
* `scripts/load_check.py`: a handful of concurrent users per endpoint, with latency percentiles (write-up in `docs/LOAD_RESULT.md`).
* `scripts/simulate_users.py --users 5000 --think 10 --seconds 60`: thousands of people connected at once, each opening the home page's
  three calls every few seconds. Run it from a second machine against a staging server (run the server with a high `RATE_LIMIT_PER_IP`, one
  generator is one address). It exits with 1 if any request failed.
* `EXPLAIN ANALYZE` on the statements in the repositories.
