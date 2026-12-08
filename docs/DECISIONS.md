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

## Open
* SMTP relay or provider for OTP and notification email (needed before the pilot).
* Hosting target and staging environment; InfoSec rules on where employee data may be hosted.
* Exact employee-master fields beyond the ones listed, and each company's payroll file format.
* Whether underwriters are split by provider (General, Life, Takaful) as modelled.
* Marking deductions as deducted or failed after payroll runs (reconciliation) and what happens to remaining deductions when an employee leaves or a policy is cancelled. The state machine allows these moves; no endpoint exists yet.
* How an employee answers a request for more information (the application can return to submitted, but there is no employee endpoint for it yet).
* Regulatory wording (using the default: terms, exclusions and free-look text shown at purchase, reviewed by Compliance).
