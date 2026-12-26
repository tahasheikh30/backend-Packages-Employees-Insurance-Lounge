# Going live

What separates a laptop demo from a real deployment, and the steps to take the second path. The demo files are for local machines only.

## What is demo-only
**Delete the `demo/` folder.** It holds all of it, and a test fails if a demo key appears anywhere outside it (and the tests).

| In `demo/` | What it is | Why it must stay off a server |
| --- | --- | --- |
| `demo.env` | Settings with fixed, public encryption keys and the console notifier | Anyone who reads the repository knows these keys |
| `demo_data.py` | Creates sample companies, employees and staff accounts, all with one well-known password | Those accounts would be open to anyone |

Separately, `python -m app.seed --illustrative` loads a placeholder catalogue with made-up rates. It is a command you choose to run, so just do not run it on a real system. The `tests/` folder is for developers and is not part of the image.

Three things stop them reaching production:
1. `.dockerignore` keeps `demo/`, `.env.*`, `tests/`, `scripts/` and `docs/` out of the image, so the demo loader and its test helpers are not there to run.
2. With `ENVIRONMENT=production` (the default) the app **refuses to start** if either encryption key is one of the public demo keys.
3. `demo/demo_data.py` refuses to run without the demo keys, and refuses any database that holds an account or company other than its own samples.

## Steps
1. **Real settings.** Copy `.env.example` into your secret store (not into git). Set `ENVIRONMENT=production`, a new `JWT_SECRET`, new `FIELD_ENCRYPTION_KEY` and `BLIND_INDEX_KEY` (each `python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"`), the real `DATABASE_URL`, `CORS_ORIGINS`, and `SMTP_*` with `NOTIFIER=smtp`. Keep the two encryption keys somewhere safe: lose them and encrypted fields (CNICs, bank details) cannot be read again.
2. **An ordinary database user.** Row level security does not apply to a superuser or a `BYPASSRLS` role, so the app refuses to start in production as one. Create a plain login that owns the database: `CREATE ROLE lounge LOGIN PASSWORD '...'; CREATE DATABASE lounge OWNER lounge;`. Back it up with `PGOPTIONS="-c app.access=all" pg_dump --enable-row-security`, since a plain `pg_dump` by this user stops at the protected tables.
3. **Create the tables.** `alembic upgrade head`. It enables the `pg_trgm` extension, which ships with PostgreSQL; on a managed database (Azure and others) allow that extension in the server settings first.
4. **Real catalogue.** Load IGI's real providers, products and plans through the portal (Providers page, plans). Do not run `--illustrative`.
5. **First administrator.** `python -m app.bootstrap --username <name> --email <address>`. It asks for the password twice at a hidden prompt and works only while no staff account exists. Further administrators, desk staff and HR users are created in the portal (Accounts).
6. **Scheduled jobs.** Add both to cron: `python -m app.maintain_policies` once a day, and `python -m app.send_payroll` every 15 minutes (it emails each company's HR its deduction file on the day and time set under "HR accounts" in the portal). The "System health" page in the staff portal shows if either stops. Point an outside uptime monitor at `/api/ready`.
7. **Shared mailboxes.** Sign in and set the underwriting, claims and securities mailboxes on the Providers page.
8. **Employees.** Load them by SAP sync or the employee upload, never by hand-written SQL.
9. **Check.** Sign in, confirm the emailed code arrives from the real SMTP server, and confirm `/api/docs` is off (`ENABLE_DOCS` unset).
10. **Capacity.** Set `WEB_CONCURRENCY` to about the number of CPU cores (the image defaults to 2). Keep `WEB_CONCURRENCY x DB_POOL_MAX` under the database's `max_connections`. Rate limits are counted per worker. See `docs/PERFORMANCE.md`, which has the server sizes and settings for 10,000 people, and why sign-in should then go through SAP.
11. **Web server.** Put nginx in front with `deploy/nginx.conf` and `deploy/lounge-headers.conf` (HTTPS, security headers, the site itself, several application servers). Change the lines marked CHANGE. A CDN for the static files is optional: follow "CDN" in the frontend README.
12. **Load test.** On a staging copy, run `scripts/simulate_users.py --users 10000` from another machine before the launch.
