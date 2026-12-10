# SAP SuccessFactors integration

Employees sign in with their SAP credentials. Their records come from SuccessFactors Employee Central. Staff accounts are unchanged (password plus emailed code).

## How sign-in works
1. The frontend sends the browser to `GET /api/auth/sso/login`. We store a one-time request id and redirect to the SAP identity provider.
2. The employee signs in at SAP. SAP posts a signed SAML response to `POST /api/auth/sso/acs`.
3. We verify it (see DECISIONS 43), find the employee by SAP user ID, and redirect the browser to `{SSO_FRONTEND_URL}/sso/callback#code=<one-time code>`, or `#error=failed` / `#error=no_access`.
4. The frontend calls `POST /api/auth/sso/exchange {"code": "..."}` and receives `access_token`, exactly as after the OTP step today. The code lasts one minute and works once.

`GET /api/auth/methods` returns `{"sso": true|false, "password": true}` so the frontend knows which sign-in screen to show: employees get the SAP button, staff keep the password form.

## How the data sync works
`POST /api/integrations/directory/sync` (group admin, super admin) starts a run in the background and returns 202 with a `run_id`; `GET /api/integrations/directory/runs` and `/runs/{run_id}` show results (fetched, created, updated, deactivated, rejected, and the rejected records by SAP user ID and field). For a schedule run `python -m app.sync_directory` from cron or a scheduler (exit code 0 success, 1 failed, 2 not configured). Suggested: nightly, plus on demand.

Mapping (app/domain/directory.py): `userId` is the employee number and SAP id; the company comes from `jobInfoNav.company` and must equal a company code created here; name from `personalInfoNav`; CNIC from the PAK/CNIC entry in `nationalIdNav`; email from the primary `emailNav`; mobile from the primary `phoneNav`; department and grade from the latest `jobInfoNav`; an `endDate` in the past means the employee has left.

When SAP sign-in or the directory is not configured, its endpoints answer 404 (they are simply not there), not 503.

## Settings (environment)
Single sign-on, all required together: `SAML_IDP_SSO_URL`, `SAML_IDP_ENTITY_ID`, `SAML_IDP_CERT` (PEM, `\n` allowed), `SAML_SP_ENTITY_ID`, `SAML_ACS_URL` (the public address of `/api/auth/sso/acs`), `SSO_FRONTEND_URL`. Optional: `SAML_ID_ATTRIBUTE` (read the user ID from this attribute instead of the NameID), `SAML_CLOCK_SKEW_SECONDS` (default 120).

Directory, all required together: `SF_API_BASE_URL`, `SF_COMPANY_ID`, `SF_CLIENT_ID`, `SF_API_USER`, `SF_SIGNING_KEY`, `SF_SIGNING_CERT` (the key and certificate registered on the SuccessFactors OAuth client).

URLs must be https outside development and test. A partial set stops the app from starting.

## Set-up checklist for the SAP administrator
1. Give them `GET /api/auth/sso/metadata` (our entity id, ACS address, HTTP-POST binding, signed assertions required).
2. They register the service provider in the identity provider and send us the IdP's sign-in URL, entity id and signing certificate (SHA-256 or stronger).
3. They register an OAuth client in SuccessFactors with our certificate, read access to `EmpEmployment` and the navigation entities above, and give us the company id, client id and API user.
4. Create each company here with the same `code` as its SAP company code.
5. Run a sync, review the rejected list, then switch employees over.

## Cut-over
The moment `SAML_*` is set, employees can no longer use passwords. Existing employee accounts keep working through SAP as soon as they carry an SAP id: run the sync first (it matches earlier uploaded employees by employee number and CNIC). Bulk upload remains as a fallback for people not in SAP.

## Limits and assumptions
Not testable here without a live tenant: field names, the OAuth assertion's issuer and audience, and what counts as active are assumptions (DECISIONS 49 and the Open list). Every run reads the full directory. The sign-in request is unsigned and IdP-initiated sign-in is not accepted.
