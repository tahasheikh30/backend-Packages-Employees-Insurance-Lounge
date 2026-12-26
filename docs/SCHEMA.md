# Schema

Baseline: `migrations/sql/0001_baseline.sql` (revision `0001`). Revision `0002` adds `users.sessions_valid_after` (server-side session revocation). Revision `0003` adds `products.pricing_strategy` and `applications.premium_period`.

## Identity and tenancy
| Table | Notes |
|---|---|
| `companies` | The 21 Group companies |
| `persons` | One row per human. CNIC stored as `cnic_enc` (AES-GCM), `cnic_bidx` (HMAC, unique), `cnic_last4` |
| `employments` | A person's employment in one company (`company_id`, `employee_no` unique per company). A person may have several, but only one **active** per company. History is kept |
| `dependents` | Spouse, children and parents of a person; ID number encrypted |
| `users` | Login accounts. Roles: employee, company_hr, group_admin, underwriter, super_admin. Lockout fields live in the database (works with several workers) |
| `user_company_access` | Companies granted to a company_hr account |
| `user_provider_access` | Providers granted to an underwriter |
| `otp_challenges` | Email OTPs: hash only, expiry, attempt counter, single use |

## Catalogue (global, maintained by underwriters)
`providers` (IGI General, IGI Life, Securities), `products`, `plans` (soft delete, versioned), `plan_rates`, `product_discounts` (one flat percentage per product, effective-dated).

## Business data (tenant tables, all carry `company_id`)
`applications` (the purchase request and its review status) -> `policies` (created for an approved application; the underwriter enters the policy number) -> `deduction_consents`, `deduction_lines` (one per policy and month) -> `payroll_export_formats`, `payroll_exports`. `claims` and `claim_documents` (files stored in PostgreSQL as `bytea`, PDF/JPEG/PNG up to 10 MB). `securities_requests` (one per employment, status only) and `securities_documents` (the three pictures, CNIC front, CNIC back and cheque leaf, JPEG/PNG up to 10 MB, stored encrypted as `bytea`). `employee_upload_batches`. `system_settings` (the shared alert mailboxes an administrator saves in the portal; no row means the environment value). `sign_in_code_rules` (whether employees and staff are asked for an emailed code; no row means they are). `payroll_schedule` (the monthly day and time the deduction files are emailed) and `payroll_sends` (which company and month have gone out).

## Tenancy guarantee
Children reference parents with a composite key `(parent_id, company_id)`, so a row can never point to a parent of another company, even if application code forgets a check. `tests/test_tenancy_db.py` proves this for every relationship.

## Row level security
Forced on every table holding employees' data (migration 0031), so it binds the table owner too. The app sets `app.access`, `app.person_id` and `app.company_ids` per transaction; `tests/test_row_level_security.py` lists the tables and proves the limits. By hand in `psql`, run `SET app.access = 'all';` first or those tables look empty.

## System tables
`idempotency_keys` (per user), `notifications_outbox` (emails are queued in the same transaction as the business change), `audit_log` (append-only; UPDATE, DELETE and TRUNCATE blocked by triggers; hash chain).

## Status lifecycles
* application: draft, submitted, in_review, info_requested, approved, rejected, withdrawn, issued
* policy: pending_number, active, expired, cancelled
* deduction line: scheduled, approved, deducted, failed, cancelled
* claim: intimated, documents_requested, under_review, approved, rejected, settled, closed

Allowed transitions are implemented as domain state machines in weeks 3 to 5; the database only restricts the set of values.
