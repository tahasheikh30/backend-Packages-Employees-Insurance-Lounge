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

## Open
* SMTP relay or provider for OTP and notification email (needed before the pilot).
* Hosting target and staging environment; InfoSec rules on where employee data may be hosted.
* Exact employee-master fields beyond the ones listed, and each company's payroll file format.
* Whether underwriters are split by provider (General, Life, Takaful) as modelled.
* Regulatory wording (using the default: terms, exclusions and free-look text shown at purchase, reviewed by Compliance).
