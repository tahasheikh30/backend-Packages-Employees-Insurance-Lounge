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

## Open
* SMTP relay or provider for OTP and notification email (needed before the pilot).
* Hosting target and staging environment; InfoSec rules on where employee data may be hosted.
* Exact employee-master fields beyond the ones listed, and each company's payroll file format.
* Whether underwriters are split by provider (General, Life, Takaful) as modelled.
* Regulatory wording (using the default: terms, exclusions and free-look text shown at purchase, reviewed by Compliance).
