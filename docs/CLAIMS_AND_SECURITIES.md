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

Not built yet: a staff screen to view the pictures or move a request along. Until it exists, nobody on the staff side can open them.
