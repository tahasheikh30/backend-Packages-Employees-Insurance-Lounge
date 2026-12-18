# Claims and securities requests (week 5)

## Endpoints
| Who | Endpoint | What |
|---|---|---|
| Employee | `POST /api/claims` (Idempotency-Key) | Report a claim on an active policy |
| Employee | `GET /api/claims`, `GET /api/claims/{id}` | Own claims with documents and the handler's note |
| Employee | `POST /api/claims/{id}/documents` | Attach a PDF, JPEG or PNG (multipart field `file`) |
| Employee | `POST /api/securities-requests` (multipart, Idempotency-Key): three pictures `cnic_front`, `cnic_back`, `cheque_leaf` | Ask IGI Securities to open an account |
| Employee | `GET /api/securities-requests` | Own requests with status and the picture names (never the pictures) |
| Claims team | `GET /api/underwriting/claims?status=` | Queue of claims routed to the caller's providers, oldest first |
| Claims team | `POST /api/underwriting/claims/{id}/status` | Move a claim; body `{status, note?}` |

## Claim lifecycle
intimated -> documents_requested | under_review | rejected
documents_requested -> under_review | rejected | closed
under_review -> documents_requested | approved | rejected
approved -> settled | closed; rejected -> closed; settled -> closed; closed is final.

## Notification triggers
| Trigger | Template | To |
|---|---|---|
| Claim reported | `claim_intimated` | the employee |
| Every status move | `claim_status_changed` (with the note) | the employee |
| Securities request stored | `securities_request_received` | the employee |

Emails go through the outbox; a mail failure never blocks the action.

## Safeguards
Provider scope on every claims-team read; owner-only access to claims and documents (404 otherwise); document bytes checked, not names; securities pictures encrypted (AES-GCM) and never returned by the API; no free text or identifiers in audit entries; HR has no claim permission.

## Opening an IGI Securities account

The employee's details already come from SAP and the employee record, so the request is only three pictures: CNIC front, CNIC back and a cheque leaf. Each must be a real JPEG or PNG (checked by its bytes, at most 10 MB) and the three must be different files. All three are checked before anything is stored, so a bad picture never leaves a half-made request. The pictures are encrypted before they reach the database. One open request per employment; a rejected request can be made again.

### The securities desk

When an employee sends a request, the securities contact gets one alert (who, employee number, company; never the pictures). The address is set in the staff portal (Providers, "Shared mailboxes"); `SECURITIES_EMAIL` is only the starting value. Empty switches the alert off.

Staff with the `securities_desk` preset (or a super admin) hold `securities.read` and `securities.process`. These are global, not tied to a provider or company, because IGI Securities is one desk.

| Call | What it does |
|---|---|
| `GET /api/securities-desk/requests` | Open requests (received and in progress) by default, or `?status=`; who asked and the picture names, never the pictures |
| `GET /api/securities-desk/requests/{id}/pictures/{kind}` | Opens one picture. Every view is audited by kind only. Sent as an attachment, `no-store`, `nosniff` |
| `POST /api/securities-desk/requests/{id}/status` | `in_progress`, `opened`, or `rejected` (a reason is required). The employee is emailed and sees the reason in their own list |

Lifecycle: submitted, then in progress or rejected; in progress, then opened or rejected. Opened and rejected are final, and a rejected employee makes a new request.

## New request email to underwriting
When an employee sends a request, the provider's underwriting mailbox (or the default one) gets an email with the employee's name, number, company, department, grade and work email, the product, plan, premium, payroll frequency and consent, everything entered on the form (vehicle, handset and IMEI, car company, destination and so on), and who else is covered by relationship and age. A one-page PDF with the same content is attached. The CNIC, dates of birth, mobile number, car registration number and family members' names are included only inside the PDF (marked CONFIDENTIAL), never in the email body. They are sealed with the field cipher while the message waits in the outbox, opened only at the moment of sending, and scrubbed after delivery. The PDF is built when the email is sent and is not stored. Keep the underwriting mailbox restricted, because the attachment holds identity data.

## Motor form: SAP customer details and vehicle papers

- The customer fields the IGI motor form shows (father or husband name, CNIC issue date, city, address, telephone, NTN, source of income, customer profile, politically exposed answers) live as one encrypted blob on the person (`persons.profile_enc`, context `persons.profile`). SAP fills it on every sync (standard fields only: CNIC issue date, address and city, NTN, landline, and `personalInfoNav.fatherName`); the HR sheet can fill it too. A field the source leaves blank is kept. The employee sees them read-only.
- Where a tenant keeps father name, source of income, customer profile and the politically exposed answers varies, so confirm the field names against the real SAP data and adjust `map_employment` in `app/domain/directory.py`.
- The employee sends up to twelve papers and pictures per vehicle request (delivery order, registration certificate, CNIC front and back, pictures 1 to 8) to `POST /api/applications/{id}/documents/{kind}`. They are checked by their bytes (PDF, JPEG, PNG, 10 MB), stored encrypted, replaced when the same kind is sent again, and only accepted while the request is open. The provider's underwriter opens them in the staff portal; every opening is audited. They are also zipped into the underwriting email (see below).
- The registration, engine and chassis numbers join the CNIC, dates of birth, mobile number and family names in the PDF only.

- **Vehicle requests email underwriting once the papers are done.** Creating a vehicle request no longer queues the email. The employee's form sends its files and then calls `POST /api/applications/{id}/documents-done` (with no files if it has none), which queues the email once (`applications.staff_notified_at`). The email carries the PDF and a zip of the papers (each named by kind, such as `cnic_front.png`). A bundle over 20 MB is not attached and the email says to open the request in the portal. The PDF's confidential section also holds the SAP customer details (father or husband name, gender, CNIC issue date, telephone, city, address, NTN, source of income, profile, politically exposed answers), sealed in the outbox like the CNIC. The zip itself is not password protected.
- If the employee closes the page before the form finishes, the request exists and shows in the staff portal, but no email is sent for it.
