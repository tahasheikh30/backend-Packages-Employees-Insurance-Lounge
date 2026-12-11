# Decisions

## Taken
1. Stack: Vite + React (employee portal and a separate admin portal), FastAPI, PostgreSQL. Six-week build.
2. Policies are issued by underwriters in the admin portal; no integration with GIMS or the Life system. The backend never generates a policy; it shows the request to underwriting, who enter or update the policy number.
3. Pricing from rate tables in the portal; one flat employee discount percentage per product.
4. Authentication: password plus emailed OTP for staff roles on every sign-in; employees use password with email OTP as the second step; reset by emailed OTP. Provided password, changed on first sign-in.
5. One person may belong to several companies (separate `employments`, one active per company).
6. HR sees enrollment and deduction data only, never claim or medical details.
7. CNIC and dependent details encrypted at rest, masked in HR views, never logged.
8. Files stored in PostgreSQL; no payment gateway for now; email notifications only.
9. Security sign-off: InfoSec team and Head of IT.
10. Super admin has access to everything (every company and provider, all HR, underwriting and admin functions). Excluded only: employee self-service actions (own purchases, claims, dependents), because a platform account has no employment. Because the role is so powerful: OTP on every sign-in, a very small number of accounts, and every access to sensitive data is written to the audit log.

11. Employees sign in with their work email, or their employee number when exactly one person holds it (employee numbers repeat across companies; the work email always works). **Please confirm.**
12. Employee accounts are created when the employee is added to the master (single add or Excel upload) and receive a temporary password by email; they must change it at first sign-in.
13. HR edits employment fields only (email, department, grade, joining date). Identity fields (name, CNIC) are set when the person is first created and are not overwritten by another company's upload.
14. A bulk upload accepts the valid rows and reports the rejected ones with row, field and reason (never the CNIC value). Maximum 5,000 rows and 10 MB per file.
15. Offboarding an employee's last active employment switches their sign-in off immediately; a rehire switches it back on with a new temporary password.
16. Signing out ends every session of the account.
17. Email OTP code delivery is queued in an outbox and removed once sent; one-time codes and temporary passwords are never kept after delivery.

18. Week 3 prices from the prototype's ILLUSTRATIVE rate tables, loaded as data (`python -m app.seed --illustrative`); IGI underwriting replaces them through the underwriting API. Bike has a product but no plan until real rates are supplied.
19. One flat discount percentage per product, effective-dated; a discount cannot start in the past.
20. The price, discount and answers are snapshotted on the application; later rate changes never alter an existing request.
21. Creating an application is idempotent (`Idempotency-Key`); an employee may withdraw until it is issued.
22. Handset and term life are priced and deducted monthly, travel per trip (one deduction), motor and health yearly (monthly, quarterly, half-yearly or annual deductions).
23. Family health ages count on the next birthday; adults 18 to 64, children 2 to 24; at most 8 dependents, one spouse.
24. Plans and rate tables are edited by underwriters within their provider grants; plans are retired, never deleted.

25. Approving an application creates its policy in `pending_number`. The underwriter issues it by entering the policy number and dates (there is no integration with the issuing systems). Issue needs the employee's consent and is idempotent. Policy numbers are unique per provider.
26. Consent to the payroll deduction is a recorded yes to a versioned wording (`CONSENT_TEXT_VERSION`), given once per application while it is open, with the time and IP address. The number of instalments is derived from the plan and frequency, never typed by the employee.
27. Issuing writes the deduction schedule: the first deduction is in the month after issue, then at the chosen frequency; odd cents go to the first instalments so the total is exact. Instalments that would be zero are dropped.
28. A policy still waiting for its number is deleted, not cancelled, when its application is withdrawn, because the schema only allows a missing number while pending. Issued policies are corrected (number, dates) with an optimistic version, never re-issued.
29. HR approves a company's deductions one month at a time (idempotent). Only approved lines go into the payroll file. Each company has its own file layout (columns, titles, delimiter, header) from a fixed list of fields that never includes medical or identity details; spreadsheet formulas in text cells are neutralised.
30. Generated payroll files are stored with their SHA-256, row count and total, can be downloaded again, and every export and download is audited. The same month can be exported again on purpose.
31. Underwriters see the employee's name, employee number, department, date of birth and the last four digits of the CNIC (never the full number). Every view of an application is audited.
32. Underwriting emails the employee about each decision (approved, rejected, more information needed, policy issued). A mail failure never blocks the decision; it is retried from the outbox.
33. A claim is reported against one of the employee's own active policies (an expired, cancelled or still-pending policy is refused, someone else's policy is a 404). The incident date must be today or earlier and inside the policy's cover. The kind of claim must suit the product (the lists come from the prototype). Reporting is idempotent.
34. A claim is routed at creation to the provider that issued the policy (`routed_provider_id`). Only underwriters granted that provider (and super admin) see it; another provider's claim is a 404.
35. Claim lifecycle: intimated, then documents_requested or under_review or rejected; documents_requested goes back to under_review; under_review to approved or rejected; approved to settled; rejected, approved and settled can be closed. Closed is final. Illegal moves are a 409. Moving to documents_requested or rejected needs a note, which the employee can read (`claims.review_note`, migration 0004). The note is never written to the audit log.
36. Claim documents are PDF, JPEG or PNG only, decided by the file's own bytes (the name and declared type only have to agree), at most 10 MB, ten per claim, and only while the claim is open. PDFs with scripts, launch actions or embedded files are refused. File names are cleaned and given the extension of the real type. Documents are stored in the database; no endpoint serves them back yet.
37. Claim references look like CLM-2026-K7Q2M9XA: random, so they reveal nothing about volume, and free of look-alike characters.
38. The employee is emailed when a claim is received and on every move (with the handler's note). The description and documents never go into an email or the audit log. HR cannot see claims at all.
39. A securities request needs a valid Pakistani IBAN (checksum verified), nominee, experience and risk comfort. The IBAN is encrypted (AES-GCM, bound to its column) and only the last four digits are kept in the clear. One open request per employment, enforced by a partial unique index. Reporting is idempotent.

40. Reconciliation: after payroll runs, HR (or group admin) reports a month's result per line (employee number, policy number, deducted or failed). Only approved lines move, in one atomic statement. Rows that match nothing, match a line that is no longer approved, or repeat an earlier row are skipped and reported back with their row number and reason, and the rest is applied (as with bulk upload). Lines not mentioned stay approved and are counted as `remaining_approved`. Idempotent; audited with counts and amounts only.
41. An employee answers an underwriter's request for more information with a message (3 to 1000 characters, stored as `applications.reply_note`, migration 0005). The request returns to submitted and so to the queue; the underwriter sees the reply. A new request for information clears the old reply. The message is never written to the audit log.

42. Employees sign in with SAP (SAML 2.0 single sign-on, HTTP-Redirect out, HTTP-POST back) when `SAML_*` is configured. Staff (HR, group admin, underwriter, super admin) keep local password plus emailed OTP. With SSO on, an employee's password login, reset and change are refused (the same generic answers as before), and any old reset or login codes stop working.
43. SAP answers are trusted only after the XML signature is verified against the identity provider's certificate (RSA-SHA256 or stronger), exactly one assertion is present and the signed part is the one read, and status, destination, issuer, audience, validity window (with a small clock skew), recipient and the request we sent all match. DTDs and entities are refused. Each request id is single use, so a captured answer cannot be replayed. Details are in docs/SAP_INTEGRATION.md.
44. After a good answer the browser is redirected to `{SSO_FRONTEND_URL}/sso/callback#code=...`. The code is random, stored only as a hash, valid for one minute and exchanged once at `POST /api/auth/sso/exchange` for the normal session token. No token ever appears in a URL. Failures redirect to `#error=failed` (anything wrong with the answer) or `#error=no_access` (signed in at SAP but not an active employee here). Nothing is ever created by a sign-in.
45. The employee is matched on the SAP user ID, stored as `employments.sf_user_id` (unique). The employee number in the Lounge is the SAP user ID. An employee created earlier by upload is matched by employee number and CNIC and gets their SAP id on the next sync.
46. The directory is pulled from SuccessFactors Employee Central over the OData API (OAuth 2.0 SAML-bearer), on a schedule (`python -m app.sync_directory`) or on demand (`POST /api/integrations/directory/sync`, group admin and super admin). One run at a time (a run that died is cleared after two hours). Each record is its own transaction: one bad record never blocks the rest.
47. The sync creates and updates active employees, and ends the employment (and the sign-in, if it was their last) of anyone the directory marks as left. Someone merely missing from an answer is never removed. Accounts created by the sync have no usable password and nobody is emailed. The sync never overwrites a person's name, CNIC, mobile, date of birth or gender after creation; it updates email, department, grade and joining date.
48. A rejected record is listed by SAP user ID and field with a plain reason, never with the value (no CNIC or email is stored in the run log). The company comes from the SAP company code and must match a company `code` here, or the record is rejected.
49. The SAP connection details (certificates, keys, client id) live only in environment settings. A half-filled configuration stops the app from starting. Errors from SAP never include response bodies, tokens or keys.

50. Requests queue for a database connection for up to 10 seconds and then get a 503, instead of failing with a 500 when the pool is full. Pool size is `DB_POOL_MAX`. Unexpected errors are logged by type and place only.
51. The week 6 security pass and load check are scripts that run against a live server and a scratch database, and a CI job runs the security pass on every push. ZAP and nuclei run from a separate weekly workflow.

52. A feature that is switched off (SAP sign-in, SAP directory) answers 404, not 503: scanners flag 5xx, and 503 wrongly suggests a fault. Every answer carries `Cross-Origin-Resource-Policy: same-origin` (CORS requests from the frontend are unaffected by it).

## Open
* SMTP relay or provider for OTP and notification email (needed before the pilot).
* Hosting target and staging environment; InfoSec rules on where employee data may be hosted.
* Exact employee-master fields beyond the ones listed, and each company's payroll file format.
* Whether underwriters are split by provider (General, Life, Takaful) as modelled.
* What happens to remaining deductions when an employee leaves or a policy is cancelled (needs a business decision; the state machine allows cancelling lines, no endpoint does yet). A failed deduction can return to scheduled in the state machine, but no endpoint retries it yet.
* Whether underwriters should be emailed when an employee answers a request for information (today it simply reappears in the queue).
* Regulatory wording (using the default: terms, exclusions and free-look text shown at purchase, reviewed by Compliance).
* How IGI Securities (or the Securities role) reads and works on account requests: the status column exists but no staff endpoint is in the contract yet.
* Whether the provider's claims team should also be emailed when a claim arrives (it would need a shared mailbox per provider).
* Serving claim documents back to the claims team (a download endpoint with auditing), and virus scanning if InfoSec requires it.
* Mtpli, Home plus Solar and Mehfooz Aurat appear in the prototype but have no product in the catalogue yet, so they cannot be claimed on.
* SAP: incremental sync (today every run reads the whole directory), updating a person's name or mobile after creation, IdP-initiated sign-in, a signed AuthnRequest, and staff signing in through SAP.
* SAP field names (`EmpEmployment`, `personNav`, `nationalIdNav` with card type CNIC, `jobInfoNav.company`, `payGrade`) and the OAuth assertion's issuer and audience are assumptions to confirm against IGI's SuccessFactors tenant; the mapping is in one file (app/domain/directory.py).
53. Access is privilege-based. A grant is one permission plus its own scope (every company or provider, or a list), so one person can approve deductions for company A and only export payroll for company B. Nothing checks a role while the system runs; an account is an employee or a staff account (`users.kind`).
54. Reading and writing are separate permissions. A write permission includes the matching read with the same scope (for example `deduction.approve` includes `deduction.read`).
55. The old roles survive only as presets: starting templates used when an account is created, or to describe what a typical account holds. Existing accounts were converted to the equivalent grants by migration 0007, so nobody gained or lost access.
56. Granting rules: you can only grant what you hold, with the same or a smaller scope; nobody changes their own privileges; an account that holds more than you do cannot be managed by you; the last active holder of `privilege.manage` cannot lose it or be deactivated; every change is audited with what was added and removed.
57. A group admin can now create other group admins and can see the staff whose privileges are a subset of its own. Before, only a super admin could. Employee accounts need `employee_account.manage`, which only the super admin preset holds, and they take no grants.
58. Two mailboxes get alerts, set by `UNDERWRITING_EMAIL` and `CLAIMS_EMAIL` (empty switches an alert off). Underwriting is emailed when an employee submits a new request and when they ask for a renewal; claims is emailed when a claim is submitted. The alerts are queued in the same transaction as the event, so a replayed request never sends twice and a failing mailbox never fails the request.
59. Alert emails name the case, the employee and the company, never what the employee wrote (claim description), identity numbers or bank details. They carry no link; the reader signs in to the portal.
60. Renewal is a request, not an action: `POST /api/policies/{id}/renewal-request` (active policies only, employee's own) tells underwriting and writes an audit entry. The policy itself does not change; underwriting issues the renewal the usual way. One mailbox per kind for now; routing by provider (General and Life) is a later option.
61. The underwriting and claims mailboxes belong to each provider (General, Life), not to the system. A new request or renewal is emailed to the underwriting mailbox of the provider that sells the product; a claim to the claims mailbox of the provider it is routed to. Admins set them with `PATCH /api/admin/providers/{id}` (permission `provider.manage`, scoped per provider like any other privilege). A provider with no mailbox of its own falls back to `UNDERWRITING_EMAIL` and `CLAIMS_EMAIL` from the settings, which are now only defaults; with neither, no alert is sent. Migration 0008 gave `provider.read` and `provider.manage` to every account that can manage privileges for everything.
62. Claim documents can be opened by the claims team of the provider the claim is routed to, through `GET /api/underwriting/claims/{claim_id}/documents/{document_id}` (needs `claim.read`, provider scope; another provider gets 404). The file is always sent as an attachment with `nosniff` and `no-store`, the filename is reduced to safe characters, and every view is audited (`claim.document_viewed`). The queue lists each claim's documents (id, name, type, size) but never their bytes.
