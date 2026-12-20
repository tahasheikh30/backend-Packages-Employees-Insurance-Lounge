# Engineering conventions

These rules are enforced by tests and CI, not by good intentions.

## Layers (checked by `tests/test_architecture.py` and `lint-imports`)
`api` -> `services` -> `repositories` -> `domain`. Dependencies point inward only.
* **domain**: business rules as objects (`CurrentUser`, `AccessScope`, `Money`, later `Product`, `Application`, `Claim`). No framework, driver or SQL.
* **repositories**: all SQL. Every method that touches tenant data takes an `AccessScope`.
* **services**: one use case per method, one unit of work (one transaction) per use case.
* **api**: parses input, calls a service, shapes output. No rules, no SQL.
* Only `config.py` and `main.py` read the environment.

## Objects, not branches
* Behaviour belongs to the object that owns the data (`CurrentUser.can`, `Money.apply_discount`).
* Each product is a strategy (pricing, eligibility, required fields); adding a product adds a class and a registry entry, never an `if` chain.
* Lifecycles (application, policy, deduction, claim) are state machines; illegal transitions raise a domain error.
* External systems sit behind ports (`Notifier`, later others) with a real adapter and a fake that pass the same contract test.
* Value objects are immutable and validated on construction (`Money`, later `PolicyNumber`, `DateRange`).

## Security rules
* Role and grants are read from the database on every request, never trusted from the token.
* Tenancy is enforced three times: the route (`scope`), the repository (`AccessScope`), and the schema (composite foreign keys).
* CNIC, B-form and IBAN: encrypted at rest (AES-GCM, column name as associated data), blind index for lookup, last four digits for display. Masked in HR views. Never logged.
* Booleans are strict; `true`/`false` only. Failed password changes count per account, not per IP.
* Money is `Decimal`/`numeric(14,2)`; floats are refused.

## Adding an endpoint
1. Add it to `app/api/contract.py` with ONE permission and a scope. `tests/test_contract.py` fails any route not listed.
2. Run `python scripts/gen_docs.py` and commit the regenerated docs (CI fails if stale).
3. Write the tests first: allowed role, every other role refused, cross-company access refused, bad input, idempotency if it creates money or state.
4. Implement route -> service -> repository.

## Adding a product
Normally data only: a product row (with its pricing strategy), plans, rate tables and the discount, through the underwriting API
(see `docs/CATALOGUE.md`). A new way of pricing is one new `PricingStrategy` class in `app/domain/pricing/strategies.py`, registered in
`STRATEGIES`, with tests for: valid answers, every invalid answer, boundaries, rate-table validation, and the plan terms it allows.

## Adding a table
Classify it in `tests/test_schema.py` (tenant or global). A tenant table needs `company_id NOT NULL` with a foreign key and an index starting with `company_id`; its children use composite foreign keys `(parent_id, company_id)`.

## Definition of done (every pull request)
Code, tests, regenerated docs, and the documentation section updated together; `ruff`, `mypy`, `lint-imports`, `bandit`, `pip-audit` and the full test suite green; coverage of domain and services at or above 90%.

## Test layers
domain unit (`test_roles_access`, `test_money`, `test_crypto`, `test_config`) -> schema and tenancy on real PostgreSQL (`test_schema`, `test_tenancy_db`, `test_audit_db`, `test_migrations`) -> app and middleware (`test_app`) -> contract (`test_contract`, `test_docs_in_sync`) -> architecture and deploy files. Service, API and tenancy-matrix tests arrive with each module.

## Rules learned while building week 2
* Permission and company scope are checked in a **route dependency** (`require`, `require_company`), before the body is parsed, so a caller gets 401/403 before any validation message.
* Failures that must be remembered (a wrong password, a wrong code) are recorded, the unit of work commits, and only then is the error raised.
* Anything that can partly fail inside a batch (spreadsheet rows) runs in a **savepoint**, so one bad row leaves nothing behind.
* Secrets (codes, temporary passwords) travel through the outbox only and are scrubbed on delivery; audit details never hold secrets or ID numbers (tests assert it).
* Every new service method gets a test for: allowed role, every other role refused, another company's data refused, bad input, and what is written to the audit log.
* `tests/test_role_matrix.py` drives every implemented endpoint with every role from the contract; it needs no change when a route is added, only the contract entry.
