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
* The browser keeps the catalogue (products, plans, icons) for a minute instead of fetching it on every page. Any change the person
  makes empties it, and it is kept per account.

## 10,000 people at once
Measured on a 2 core machine that also ran Postgres, nginx and the load generator. 10,000 different employees, each with a policy, all
active in the same three minutes, each opening the home page (three calls) about every two minutes: about 280 requests a second.

| | Before | After |
| --- | --- | --- |
| Typical wait | 12 s | **9 ms** (through nginx) |
| 95 in 100 within | 27 s | 0.4 s |
| Failed requests | 0 | 0 |
| Application CPU per request | 3.7 to 5.0 ms | about 2.0 ms |
| Postgres CPU per request | 2.2 to 2.4 ms | about 1.4 ms |
| Page opened while 200 people sign in non-stop | 27 s, and some sign-ins refused (503) | 22 ms, none refused |

**Not measured:** 10,000 people clicking faster than that. Asked for 1,000 requests a second, this machine served about 350 and people waited
seconds, because its two cores were full. The sizes below are worked out from CPU per request. Confirm them on the real servers with
`scripts/simulate_users.py` before launch.

### What was changed
* **Password checks hold nothing.** Sign-in kept a database connection and a request thread during the quarter second a password check
  takes, so a morning rush froze everybody. The check now runs with no connection, on `SIGN_IN_THREADS` threads of its own (default 1 per worker).
* **Email holds nothing.** See `EMAIL_SENDERS` above.
* **Fewer round trips.** The session check is one query instead of two, pages that only read skip BEGIN and COMMIT, and a wallet asks once for the
  people on all its policies instead of once per policy.
* **The catalogue is built once** and kept `CATALOGUE_CACHE_SECONDS` (default 15) in each worker. An edited plan shows within that time (browsers
  also keep it for a minute). Quotes and purchases always read the live plan, so nobody can buy a plan taken off sale.
* **Rate limits count people.** Each signed-in person has `RATE_LIMIT_PER_USER` (default 600 a minute). Requests without a valid session, and all sign-in
  routes, still count against the address.
* **uvloop and httptools** replace the pure Python event loop and HTTP parser (not on Windows, where the server runs without them).
* **nginx** (`deploy/nginx.conf`) takes TLS, the static site, compression and slow connections, and spreads requests over several servers. It held
  thousands of browser connections over about 260 connections to the application.

### Servers for 10,000 people
| How busy | Requests a second | Application cores | Postgres cores |
| --- | --- | --- | --- |
| Everyone signed in, a page every 30 seconds | 1,000 | 4 | 4 |
| Everyone clicking without a pause, a page every 10 seconds | 3,000 | 12 (for example 2 servers of 6, or 3 of 4) | 8 |

These leave about 40% spare. Use at least two application servers either way, so one can fail or be updated.

### Settings that go with it
| Setting | Value | Why |
| --- | --- | --- |
| `WEB_CONCURRENCY` | cores of that server | one worker keeps one core busy |
| `DB_POOL_MAX` | 8 | a request holds a connection for a few milliseconds |
| Postgres `max_connections` | all workers x 8 + 20 (12 workers: 116, so set 150) | the default of 100 is too low for 12 workers. PgBouncer also works: no start-up options or prepared statements are used |
| Postgres `shared_buffers` | a quarter of its memory | the default is 128 MB |
| `TRUSTED_PROXIES` | 1 | limits must see the person's address, not nginx's |
| `AUTH_RATE_LIMIT_PER_IP` | 3000 if people share an office address | **the default of 60 a minute would refuse most of an office in the morning.** Guessing is still stopped: five wrong passwords lock the account |
| `RATE_LIMIT_PER_IP` | 20000 if people share an office address | covers sign-in and requests without a session |
| `net.core.somaxconn` (Linux) | 16384 | room for thousands of new connections in the same second |

### Signing in is the tightest limit
* **CPU:** one core checks roughly 7 passwords a second. 10,000 people in 30 minutes is 6 a second (one core); in 5 minutes it is 33 a second (5 cores).
* **Emailed codes:** a Microsoft 365 mailbox sends **30 messages a minute and 10,000 recipients a day**, over at most 3 connections
  ([Microsoft](https://learn.microsoft.com/en-us/exchange/troubleshoot/send-emails/smtp-submission-improvements)). 10,000 codes would take over five hours.
  No change to this application can lift that.
* **So with 10,000 employees, turn on SAP single sign-on** (`docs/SAP_INTEGRATION.md`): it needs no password check and no emailed code. Otherwise send
  through a mail service made for volume, and raise `EMAIL_SENDERS`.

### If it is still overloaded
`UVICORN_LIMIT_CONCURRENCY` (per worker, start at about 200) answers 503 at once above that many requests in flight, instead of making everybody wait. The
application already answers 503 when no database connection frees up within 10 seconds.

## Repeating the measurements
* `scripts/load_check.py`: a handful of concurrent users per endpoint, with latency percentiles (write-up in `docs/LOAD_RESULT.md`).
* `scripts/simulate_users.py --users 10000 --think 10 --seconds 60`: thousands of people connected at once, each opening the home page's
  three calls every few seconds. Run it from a second machine against a staging server (run the server with a high `RATE_LIMIT_PER_IP`, one
  generator is one address). It exits with 1 if any request failed.
* `EXPLAIN ANALYZE` on the statements in the repositories.

## The staff dashboard and policy search
Timed on 50,000 employees, 148,750 policies and 1.8 million deduction lines, five times the size planned for, on a 2-core machine that also ran the database: the dashboard took 0.12 s for one company's HR, 0.22 s for an underwriter and 0.53 s for a super admin, who gets every section; the policy search took 0.03 to 0.4 s, slowest for a name typed by an underwriter who sees every employer. Only staff open these pages, so nothing is cached and the figures are always current. An index on `policies (created_at)` was tried and left out: it saved 0.07 s on the first page of an unfiltered list and nothing on a search.

### The search and its indexes (migration 0028)

Same data, same machine. The search now picks the ids of one page first and joins the other tables for those alone; before, it joined them for every matching policy and then kept 50. Name, employee number and policy number are looked up separately, so each uses a trigram index (`pg_trgm`). The indexes alone changed nothing for a typed search.

| Search, as an underwriter | Before | After |
| --- | --- | --- |
| Unfiltered | 285 ms | 99 ms |
| Part of a name | 486 ms | 111 ms |
| Part of an employee number | 428 ms | 15 ms |
| Ending from a date | 191 ms | 46 ms |

A search of one or two letters cannot use a trigram index and matches a large part of everything: about 0.4 s, as before. The other three new indexes are for cover in force (two) and the payroll totals by month.

## With row level security on
Measured on 30,000 employees, 30,000 policies and 180,000 deduction lines, connected as an ordinary role. **Measure with an ordinary role:
a superuser skips the row rules, so its timings say nothing about production.**

| Page | Before | After | Why |
| --- | --- | --- | --- |
| Policy search by name or number, all companies | 2745 ms | 77 ms | Joins misjudged under the row rules, now matched through hashes |
| Policy search, HR of one company | 2745 ms | 150 ms | The same |
| Staff plan list | 39 queries | 4 queries | One query per plan, now one for all (`tests/test_query_counts.py`) |

JIT is off for the app's connections: compiling took about 30 ms a query, longer than the queries themselves.
