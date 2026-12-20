# Packages Employees Insurance Lounge, backend

FastAPI + PostgreSQL. Employees of the Packages Group companies request insurance; underwriters review
and issue; company HR handles premium deductions. Built to the same standard as the Attendance
Intelligence backend.

**Delivered:** week 1 (foundation: configuration, domain rules, schema, API contract, test harness) and week 2
(sign-in with email OTP, sessions, lockout, password change and reset, unit of work and scoped repositories, employee
master with Excel upload, user/grant/company administration, audit writer, notification outbox, rate and body limits).
See `docs/`, and start with `docs/ARCHITECTURE.md`.

## Run the tests
```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
# a throwaway PostgreSQL; the database name MUST contain "test" (the suite refuses otherwise)
export TEST_DATABASE_URL=postgresql://lounge:lounge@localhost:5432/lounge_test
pytest                      # DB tests are skipped if PostgreSQL is unreachable; REQUIRE_DB=1 makes that an error
ruff check . && mypy && lint-imports
python scripts/gen_docs.py  # regenerate docs/SCOPE_MATRIX.md and docs/API_CONTRACT.md
```

## Run the app
For a demo or UAT on a laptop (sample data, step by step, Windows too) see `docs/RUN_LOCALLY.md`.

```bash
cp .env.example .env        # fill in real values, never commit them
alembic upgrade head        # needs DATABASE_URL
uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-server-header
```

## Layout
```
app/domain/        pure rules: roles, access scope, money, errors (no I/O)
app/core/          infrastructure: field encryption
app/middleware/    NUL guard, catch-all, security headers
app/api/           contract.py (every endpoint, permission and scope) and routers
app/services/      use cases (from week 2)
app/repositories/  all SQL, every tenant query takes an AccessScope; unit of work
migrations/        Alembic; the baseline is plain SQL in migrations/sql/
tests/             see docs/CONVENTIONS.md
```

## Documents
| File | What |
|---|---|
| `docs/CONVENTIONS.md` | Engineering rules, how to add a product or endpoint, definition of done |
| `docs/SCHEMA.md` | Tables, tenancy and data-protection design |
| `docs/AUTH.md` | Sign-in, codes, lockout, sessions, password rules |
| `docs/CATALOGUE.md` | Pricing strategies, rate tables, discount, quotes, applications, idempotency |
| `docs/SCOPE_MATRIX.md` | Role and permission matrix (generated) |
| `docs/API_CONTRACT.md` | Every endpoint with permission, roles, scope, week (generated) |
| `docs/DECISIONS.md` | Decisions taken so far and the ones still open |
