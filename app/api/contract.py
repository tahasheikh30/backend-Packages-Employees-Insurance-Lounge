"""The API contract: the single source of truth for every endpoint.

Each endpoint names ONE permission (or is public / any signed-in user). Allowed roles are derived
from app.domain.privileges, never repeated here. docs/API_CONTRACT.md is generated from this file, and
tests/test_contract.py fails if a route exists in the app that is not listed here.

scope:  public | self (caller's own records) | company (path company_id must be in the caller's
        scope) | provider (restricted to the underwriter's provider grants) | global
idempotent: the request needs an Idempotency-Key header (money or state creating writes).
"""
from __future__ import annotations

from dataclasses import dataclass

from app.domain.privileges import Permission as P


@dataclass(frozen=True)
class Endpoint:
    method: str
    path: str
    summary: str
    permission: P | None          # None for public and for 'any signed-in user' endpoints
    scope: str
    public: bool = False
    idempotent: bool = False
    week: int = 1                 # build week in which it is delivered


def E(method: str, path: str, summary: str, permission: P | None, scope: str, *,
      public: bool = False, idempotent: bool = False, week: int = 1) -> Endpoint:
    return Endpoint(method, path, summary, permission, scope, public, idempotent, week)


ENDPOINTS: tuple[Endpoint, ...] = (
    # ---- platform and authentication (weeks 1-2)
    E("GET", "/api/health", "Liveness check", None, "public", public=True, week=1),
    E("GET", "/api/ready", "Readiness check: the database answers and is up to date", None, "public", public=True, week=1),
    E("POST", "/api/auth/login", "Step 1: username and password; sends the email OTP, or signs in where codes are switched off", None, "public", public=True, week=2),
    E("POST", "/api/auth/otp/verify", "Step 2: verify the emailed OTP and receive the session token", None, "public", public=True, week=2),
    E("POST", "/api/auth/otp/resend", "Resend the OTP (rate limited)", None, "public", public=True, week=2),
    E("POST", "/api/auth/password/forgot", "Send a password-reset OTP (same answer for unknown accounts)", None, "public", public=True, week=2),
    E("POST", "/api/auth/password/reset", "Reset the password with the OTP", None, "public", public=True, week=2),
    E("POST", "/api/auth/password/change", "Change own password (forced on first sign-in)", P.PROFILE_READ_OWN, "self", week=2),
    E("POST", "/api/auth/logout", "End the session", P.PROFILE_READ_OWN, "self", week=2),
    E("POST", "/api/auth/sessions/revoke-others", "Sign out every other device and get a fresh session", P.PROFILE_READ_OWN, "self", week=7),
    E("GET", "/api/me/sign-ins", "Own last ten sign-ins: when and how", P.PROFILE_READ_OWN, "self", week=7),
    E("GET", "/api/auth/methods", "Which sign-in methods are on (SAP single sign-on or password)", None, "public", public=True, week=6),
    E("GET", "/api/auth/sso/login", "Start SAP single sign-on: redirects to the SAP identity provider", None, "public", public=True, week=6),
    E("POST", "/api/auth/sso/acs", "SAML assertion consumer: SAP posts the signed answer here, the browser is sent on to the frontend", None, "public", public=True, week=6),
    E("POST", "/api/auth/sso/exchange", "Swap the one-time code from the frontend redirect for the session token", None, "public", public=True, week=6),
    E("GET", "/api/auth/sso/metadata", "Service-provider SAML metadata for the SAP administrator", None, "public", public=True, week=6),
    E("GET", "/api/me", "Signed-in user, role and grants", P.PROFILE_READ_OWN, "self", week=2),
    E("GET", "/api/dashboard", "Figures about the caller's own work, one section per permission held", P.PROFILE_READ_OWN, "self", week=7),
    E("GET", "/api/me/preferences", "Own saved choices: theme, density, text size, animations and optional emails", P.PROFILE_READ_OWN, "self", week=6),
    E("PATCH", "/api/me/preferences", "Save own choices; only the ones named change", P.PROFILE_READ_OWN, "self", week=6),
    E("GET", "/api/me/employments", "Own employments (one per company) with the details shown read-only on the purchase form", P.PROFILE_READ_OWN, "self", week=2),
    # ---- employee
    E("GET", "/api/dependents", "Own dependents (masked ID numbers)", P.DEPENDENT_MANAGE_OWN, "self", week=3),
    E("POST", "/api/dependents", "Add a dependent", P.DEPENDENT_MANAGE_OWN, "self", week=3),
    E("PATCH", "/api/dependents/{dependent_id}", "Edit a dependent", P.DEPENDENT_MANAGE_OWN, "self", week=3),
    E("DELETE", "/api/dependents/{dependent_id}", "Remove a dependent", P.DEPENDENT_MANAGE_OWN, "self", week=3),
    E("GET", "/api/catalogue/products", "Products and active plans with employee prices", P.CATALOGUE_READ, "global", week=3),
    E("GET", "/api/catalogue/icons", "Staff-added product icons as SVG path data", P.CATALOGUE_READ, "global", week=3),
    E("GET", "/api/catalogue/products/{product_id}", "One product with plans and terms", P.CATALOGUE_READ, "global", week=3),
    E("POST", "/api/quotes", "Price a plan for the employee and members (no data saved)", P.QUOTE_CREATE_OWN, "self", week=3),
    E("POST", "/api/applications", "Submit a purchase request for underwriting review", P.APPLICATION_CREATE_OWN, "self", idempotent=True, week=3),
    E("GET", "/api/applications", "Own applications", P.APPLICATION_READ_OWN, "self", week=3),
    E("GET", "/api/applications/{application_id}", "One own application with status history", P.APPLICATION_READ_OWN, "self", week=3),
    E("POST", "/api/applications/{application_id}/withdraw", "Withdraw before approval", P.APPLICATION_CREATE_OWN, "self", week=3),
    E("POST", "/api/applications/{application_id}/consent", "Give electronic consent to the payroll deduction", P.CONSENT_GIVE_OWN, "self", idempotent=True, week=4),
    E("POST", "/api/applications/{application_id}/reply", "Answer an underwriter's request for more information", P.APPLICATION_CREATE_OWN, "self", week=4),
    E("GET", "/api/policies", "Own policies (the wallet)", P.POLICY_READ_OWN, "self", week=4),
    E("GET", "/api/policies/{policy_id}", "One own policy", P.POLICY_READ_OWN, "self", week=4),
    E("POST", "/api/policies/{policy_id}/renewal-request", "Ask for the policy to be renewed (emails underwriting)", P.POLICY_RENEW_OWN, "self", idempotent=True, week=7),
    E("POST", "/api/policies/{policy_id}/cancellation-request", "Ask for the policy to be cancelled with a reason (emails underwriting)", P.POLICY_CANCEL_OWN, "self", idempotent=True, week=7),
    E("POST", "/api/claims", "Intimate a claim; routed to the provider's underwriters", P.CLAIM_CREATE_OWN, "self", idempotent=True, week=5),
    E("GET", "/api/claims", "Own claims and status", P.CLAIM_READ_OWN, "self", week=5),
    E("GET", "/api/claims/{claim_id}", "One own claim", P.CLAIM_READ_OWN, "self", week=5),
    E("POST", "/api/claims/{claim_id}/documents", "Upload a claim document (PDF/JPEG/PNG, 10 MB)", P.CLAIM_CREATE_OWN, "self", week=5),
    E("POST", "/api/applications/{application_id}/documents/{kind}", "Send a paper or picture with a vehicle request (PDF/JPEG/PNG, 10 MB, stored encrypted)", P.APPLICATION_CREATE_OWN, "self", week=7),
    E("POST", "/api/applications/{application_id}/documents-done", "Tell underwriting the papers are sent; it then gets the request email with a PDF and a zip of the papers (once)", P.APPLICATION_CREATE_OWN, "self", week=7),
    E("POST", "/api/securities-requests", "Request an IGI Securities account with three pictures (CNIC front, CNIC back, cheque leaf)", P.SECURITIES_REQUEST_OWN, "self", idempotent=True, week=5),
    E("GET", "/api/securities-requests", "Own IGI Securities requests with their status and pictures (names only)", P.SECURITIES_REQUEST_OWN, "self", week=5),
    # ---- company HR and group admin (never claims or medical details)
    E("GET", "/api/hr/companies", "Companies the caller may manage", P.EMPLOYMENT_READ, "company", week=2),
    E("GET", "/api/hr/policies", "Search every policy of the caller's companies: who bought what, and what became of it", P.ENROLLMENT_READ, "company", week=7),
    E("GET", "/api/hr/policies/choices", "Companies and products to filter those policies by", P.ENROLLMENT_READ, "company", week=7),
    E("GET", "/api/hr/policies/{policy_id}", "One policy with its payments and the employee's other policies; never claims (audited)", P.ENROLLMENT_READ, "company", week=7),
    E("GET", "/api/companies/{company_id}/employments", "Employees of one company", P.EMPLOYMENT_READ, "company", week=2),
    E("POST", "/api/companies/{company_id}/employments", "Add an employee", P.EMPLOYMENT_MANAGE, "company", week=2),
    E("PATCH", "/api/companies/{company_id}/employments/{employment_id}", "Edit an employee", P.EMPLOYMENT_MANAGE, "company", week=2),
    E("POST", "/api/companies/{company_id}/employments/{employment_id}/deactivate", "Remove an employee (offboarding)", P.EMPLOYMENT_MANAGE, "company", week=2),
    E("POST", "/api/companies/{company_id}/employments/upload", "Bulk upload the employee master (Excel)", P.EMPLOYMENT_MANAGE, "company", week=2),
    E("GET", "/api/companies/{company_id}/enrollments", "Who enrolled in what, with premium (no medical detail)", P.ENROLLMENT_READ, "company", week=4),
    E("GET", "/api/companies/{company_id}/deductions", "Scheduled deductions by period", P.DEDUCTION_READ, "company", week=4),
    E("POST", "/api/companies/{company_id}/deductions/approve", "Approve a period's deductions", P.DEDUCTION_APPROVE, "company", idempotent=True, week=4),
    E("POST", "/api/companies/{company_id}/deductions/reconcile", "Report which approved deductions payroll took or could not take", P.DEDUCTION_RECONCILE, "company", idempotent=True, week=4),
    E("GET", "/api/companies/{company_id}/payroll-formats", "Company deduction file formats", P.PAYROLL_FORMAT_READ, "company", week=4),
    E("PUT", "/api/companies/{company_id}/payroll-formats/{format_id}", "Create or change a deduction file format", P.PAYROLL_FORMAT_MANAGE, "company", week=4),
    E("GET", "/api/companies/{company_id}/payroll-exports", "Generated deduction files", P.PAYROLL_EXPORT, "company", week=4),
    E("POST", "/api/companies/{company_id}/payroll-exports", "Generate the deduction file for a period", P.PAYROLL_EXPORT, "company", idempotent=True, week=4),
    E("GET", "/api/companies/{company_id}/payroll-exports/{export_id}/download", "Download a generated deduction file (CSV)", P.PAYROLL_EXPORT, "company", week=4),
    # ---- underwriting
    E("GET", "/api/underwriting/applications", "Review queue", P.APPLICATION_READ, "provider", week=4),
    E("GET", "/api/underwriting/applications/{application_id}", "Application with the employee's details", P.APPLICATION_READ, "provider", week=4),
    E("POST", "/api/underwriting/applications/{application_id}/start-review", "Take an application into review", P.APPLICATION_REVIEW, "provider", week=4),
    E("POST", "/api/underwriting/applications/{application_id}/request-info", "Ask the employee for more information", P.APPLICATION_REVIEW, "provider", week=4),
    E("POST", "/api/underwriting/applications/{application_id}/approve", "Approve", P.APPLICATION_REVIEW, "provider", week=4),
    E("POST", "/api/underwriting/applications/{application_id}/reject", "Reject with a reason", P.APPLICATION_REVIEW, "provider", week=4),
    E("POST", "/api/underwriting/applications/{application_id}/issue", "Enter the policy number and dates; the policy is issued", P.POLICY_ISSUE, "provider", idempotent=True, week=4),
    E("GET", "/api/underwriting/policies", "Search every policy of the underwriter's providers: who bought what, and what became of it", P.APPLICATION_READ, "provider", week=7),
    E("GET", "/api/underwriting/policies/choices", "Companies and products to filter those policies by", P.APPLICATION_READ, "provider", week=7),
    E("GET", "/api/underwriting/policies/{policy_id}", "One policy with its people, payments, claims and the employee's other policies (audited)", P.APPLICATION_READ, "provider", week=7),
    E("PATCH", "/api/underwriting/policies/{policy_id}", "Update the policy number or dates", P.POLICY_ISSUE, "provider", week=4),
    E("GET", "/api/underwriting/cancellation-requests", "Policies whose employee has asked to cancel, with the reason", P.POLICY_ISSUE, "provider", week=7),
    E("GET", "/api/underwriting/policies/{policy_id}/cancel-preview", "What a cancellation from a date would settle: free look or pro rata, refund", P.POLICY_ISSUE, "provider", week=7),
    E("POST", "/api/underwriting/policies/{policy_id}/cancel", "Cancel a policy from a date: free look or pro-rata refund, later instalments cancelled", P.POLICY_ISSUE, "provider", week=7),
    E("GET", "/api/underwriting/products", "Products of the underwriter's providers, including those without plans", P.PLAN_READ, "provider", week=3),
    E("GET", "/api/underwriting/options", "Choices for the catalogue screens: providers, categories, icons and pricing methods", P.PLAN_READ, "provider", week=3),
    E("GET", "/api/admin/catalogue/categories", "Every product category, including ones taken out of use", P.PROVIDER_READ, "global", week=3),
    E("POST", "/api/admin/catalogue/categories", "Add a product category", P.PROVIDER_MANAGE, "global", week=3),
    E("PATCH", "/api/admin/catalogue/categories/{code}", "Rename, reorder, regroup or retire a category", P.PROVIDER_MANAGE, "global", week=3),
    E("GET", "/api/admin/catalogue/icons", "Built-in and staff-added product icons", P.PROVIDER_READ, "global", week=3),
    E("POST", "/api/admin/catalogue/icons", "Add a product icon from SVG path data", P.PROVIDER_MANAGE, "global", week=3),
    E("PUT", "/api/admin/catalogue/icons/{code}", "Change an added icon's name or drawing", P.PROVIDER_MANAGE, "global", week=3),
    E("DELETE", "/api/admin/catalogue/icons/{code}", "Remove an added icon no product uses", P.PROVIDER_MANAGE, "global", week=3),
    E("POST", "/api/underwriting/products", "Add a product to a provider", P.PLAN_MANAGE, "provider", week=3),
    E("PATCH", "/api/underwriting/products/{product_id}", "Edit a product's name, category, description, icon or whether it is on sale", P.PLAN_MANAGE, "provider", week=3),
    E("GET", "/api/underwriting/plans", "Plans of the underwriter's providers", P.PLAN_READ, "provider", week=3),
    E("POST", "/api/underwriting/plans", "Add a plan", P.PLAN_MANAGE, "provider", week=3),
    E("PATCH", "/api/underwriting/plans/{plan_id}", "Modify a plan", P.PLAN_MANAGE, "provider", week=3),
    E("DELETE", "/api/underwriting/plans/{plan_id}", "Retire a plan (soft delete)", P.PLAN_MANAGE, "provider", week=3),
    E("PUT", "/api/underwriting/plans/{plan_id}/rates", "Replace a plan's rate table", P.PLAN_MANAGE, "provider", week=3),
    E("PUT", "/api/underwriting/products/{product_id}/discount", "Set the flat employee discount percentage", P.DISCOUNT_MANAGE, "provider", week=3),
    E("GET", "/api/underwriting/claims", "Claims routed to the underwriter's providers", P.CLAIM_READ, "provider", week=5),
    E("GET", "/api/underwriting/claims/{claim_id}/documents/{document_id}", "Download a claim document (audited)", P.CLAIM_READ, "provider", week=5),
    E("GET", "/api/underwriting/applications/{application_id}/documents/{kind}", "Open a paper or picture sent with a vehicle request (audited)", P.APPLICATION_READ, "provider", week=7),
    E("GET", "/api/securities-desk/requests", "IGI Securities account requests (open by default)", P.SECURITIES_READ, "global", week=7),
    E("GET", "/api/securities-desk/requests/{request_id}/pictures/{kind}", "Open one picture of a request (audited)", P.SECURITIES_READ, "global", week=7),
    E("POST", "/api/securities-desk/requests/{request_id}/status", "Move a request: in progress, opened, or not accepted with a reason", P.SECURITIES_PROCESS, "global", week=7),
    E("POST", "/api/underwriting/claims/death", "Register a nominee's death claim on a policy (the nominee cannot sign in)", P.CLAIM_PROCESS, "provider", week=5),
    E("POST", "/api/underwriting/claims/{claim_id}/status", "Move a claim to its next status", P.CLAIM_PROCESS, "provider", week=5),
    # ---- administration
    E("GET", "/api/admin/permissions", "Everything that can be granted, with its scope kind, and the account presets", P.PRIVILEGE_READ, "global", week=7),
    E("GET", "/api/admin/users", "List the accounts the caller may manage (staff, and employees with employee_account.manage)", P.USER_READ, "global", week=2),
    E("POST", "/api/admin/users", "Create a staff account from a preset or an explicit privilege list", P.USER_MANAGE, "global", week=2),
    E("PATCH", "/api/admin/users/{user_id}", "Edit, activate or deactivate an account", P.USER_MANAGE, "global", week=2),
    E("POST", "/api/admin/users/{user_id}/reset-password", "Issue a new temporary password", P.USER_MANAGE, "global", week=2),
    E("GET", "/api/admin/users/{user_id}/privileges", "Read an account's privileges, each with its own scope", P.PRIVILEGE_READ, "global", week=7),
    E("PUT", "/api/admin/users/{user_id}/privileges", "Replace an account's privileges (never more than the caller holds)", P.PRIVILEGE_MANAGE, "global", week=7),
    E("GET", "/api/admin/mailboxes", "The default underwriting and claims mailboxes and the IGI Securities contact", P.INTEGRATION_READ, "global", week=7),
    E("PATCH", "/api/admin/mailboxes", "Set those mailboxes (empty switches an alert off)", P.INTEGRATION_MANAGE, "global", week=7),
    E("POST", "/api/errors", "Report a failure on the caller's screen (cleaned of personal data before it is kept)", P.PROFILE_READ_OWN, "self", week=7),
    E("GET", "/api/admin/errors", "Failures from the server and the browser, one line per fault", P.ERROR_READ, "global", week=7),
    E("POST", "/api/admin/errors/{report_id}/resolve", "Mark a fault as fixed (it reopens if it happens again)", P.ERROR_MANAGE, "global", week=7),
    E("GET", "/api/admin/health", "Whether the database, email, scheduled jobs and error list are in order", P.ERROR_READ, "global", week=7),
    E("GET", "/api/admin/sign-in-codes", "Whether employees and staff are asked for an emailed sign-in code", P.SECURITY_MANAGE, "global", week=7),
    E("PUT", "/api/admin/sign-in-codes", "Switch the sign-in code on or off for employees and for staff", P.SECURITY_MANAGE, "global", week=7),
    E("GET", "/api/admin/hr-accounts", "Each company with the HR accounts that receive its payroll file", P.USER_READ, "global", week=7),
    E("GET", "/api/admin/payroll-schedule", "When the payroll files are emailed to each company's HR", P.INTEGRATION_READ, "global", week=7),
    E("PUT", "/api/admin/payroll-schedule", "Set that monthly day and time, or switch sending off", P.INTEGRATION_MANAGE, "global", week=7),
    E("GET", "/api/admin/providers", "Providers with their underwriting and claims mailboxes", P.PROVIDER_READ, "global", week=7),
    E("PATCH", "/api/admin/providers/{provider_id}", "Set a provider's underwriting and claims mailboxes", P.PROVIDER_MANAGE, "global", week=7),
    E("GET", "/api/admin/companies", "List companies", P.COMPANY_READ, "global", week=2),
    E("POST", "/api/admin/companies", "Create a company", P.COMPANY_MANAGE, "global", week=2),
    E("PATCH", "/api/admin/companies/{target_id}", "Rename a company or switch it off (no new applications from its employees)", P.COMPANY_MANAGE, "global", week=2),
    E("GET", "/api/admin/audit", "Audit log with chain verification", P.AUDIT_READ, "global", week=2),
    E("POST", "/api/integrations/directory/sync", "Pull the employee directory from SAP SuccessFactors now (runs in the background)", P.INTEGRATION_MANAGE, "global", week=6),
    E("GET", "/api/integrations/directory/runs", "Directory sync history", P.INTEGRATION_READ, "global", week=6),
    E("GET", "/api/integrations/directory/runs/{run_id}", "One directory sync run, with what was rejected and why", P.INTEGRATION_READ, "global", week=6),
)
