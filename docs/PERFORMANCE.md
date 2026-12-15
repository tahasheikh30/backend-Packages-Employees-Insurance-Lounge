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

## Repeating the measurements
`scripts/load_check.py` (concurrent users against a running server) and `EXPLAIN ANALYZE` on the statements in the repositories.
