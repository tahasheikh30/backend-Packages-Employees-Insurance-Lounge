# Claims and securities requests (week 5)

## Endpoints
| Who | Endpoint | What |
|---|---|---|
| Employee | `POST /api/claims` (Idempotency-Key) | Report a claim on an active policy |
| Employee | `GET /api/claims`, `GET /api/claims/{id}` | Own claims with documents and the handler's note |
| Employee | `POST /api/claims/{id}/documents` | Attach a PDF, JPEG or PNG (multipart field `file`) |
| Employee | `POST /api/securities-requests` (Idempotency-Key) | Ask IGI Securities to open an account |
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
Provider scope on every claims-team read; owner-only access to claims and documents (404 otherwise); document bytes checked, not names; IBAN encrypted, last four kept; no free text or identifiers in audit entries; HR has no claim permission.
