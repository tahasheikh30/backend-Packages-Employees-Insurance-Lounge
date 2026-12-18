# Review, policies, consent and payroll (week 4)

## The journey of one request

| Step | Who | Endpoint | Application | Policy |
|---|---|---|---|---|
| Submit | employee | `POST /api/applications` | submitted | none |
| Take into review | underwriter | `POST /api/underwriting/applications/{id}/start-review` | in_review | none |
| Ask for more | underwriter | `.../request-info` (note required) | info_requested | none |
| Reject | underwriter | `.../reject` (note required) | rejected | none |
| Approve | underwriter | `.../approve` | approved | pending_number |
| Consent to payroll deduction | employee | `POST /api/applications/{id}/consent` | unchanged | unchanged |
| Issue | underwriter | `.../issue` (number, start, end) | issued | active, with deduction lines |
| Withdraw | employee | `POST /api/applications/{id}/withdraw` | withdrawn | pending policy deleted |

The purchase form collects consent and sends `consent_text_version` with `POST /api/applications`, so the request and
its consent are saved together. Consent can also be given at any time while the request is open (submitted, in review, info requested or approved), once. Issue needs an approved application and consent.

## Who sees what

* **Underwriters** see only applications of their provider grants (another provider's application answers `404`). The detail shows the employee's name, number, department, date of birth, the last four digits of the CNIC, the members covered and the form answers. Every view is audited.
* **HR** sees enrollments (who, which product and plan, premium, instalment, policy number and status, number of members covered) and the deduction lines of their own company. Never the form answers, dependent names or identity numbers.
* **Employees** see their own policy wallet: cards with number, cover dates, premium, renewal date and the deduction schedule.

## Deductions

* The schedule is written when the policy is issued. `year` plans split the net premium into 12, 4, 2 or 1 instalments; `month` plans deduct the monthly premium for twelve months; `trip` plans deduct once. The first deduction is the month after issue.
* Line states: `scheduled`, `approved`, `deducted`, `failed`, `cancelled`. Allowed moves are in `app/domain/deduction.py`. HR approval moves `scheduled` to `approved` for one company and one month in a single statement, so a repeat or a race never counts a line twice.
* `GET /companies/{id}/deductions?period=2027-01` returns the lines, the count per status and the amount still expected (cancelled lines are counted in `by_status` but not in `amount_total`).

## Payroll files

1. HR defines a layout with `PUT /companies/{id}/payroll-formats/{format_id}`: delimiter (`,` `;` `|` tab), header on or off, and 1 to 12 columns chosen from `employee_no`, `employee_name`, `department`, `policy_number`, `product`, `plan`, `period`, `amount`, `company`. `employee_no` and `amount` are required.
2. `POST /companies/{id}/payroll-exports` with `{period, format_id}` builds the file from the **approved** lines of that month and stores it with its SHA-256, row count and total.
3. `GET .../payroll-exports/{export_id}/download` returns the CSV as an attachment. Exports and downloads are audited without the file content.

## Concurrency and retries

Issue, consent, deduction approval and export are idempotent (`Idempotency-Key`): the same key and request returns the stored answer, the same key with a different request is a `409`. Review moves and issue lock the application row, so two reviewers take turns and only one issue can succeed. Issue is also covered by a real-database race test.

## Not in week 4

Marking deductions deducted or failed (reconciliation), cancelling remaining deductions when a policy ends or an employee leaves, and the employee's answer to a request for more information. They are listed under Open in DECISIONS.md.

## Reconciliation and the employee's reply (week 4 gaps)
* `POST /api/companies/{id}/deductions/reconcile` (Idempotency-Key): body `{period, results:[{employee_no, policy_number, outcome: deducted|failed}]}` (1 to 5000 rows). Answer: counts, amounts, `skipped` rows with a reason (`not_found`, `not_approved`, `duplicate`) and `remaining_approved`.
* `POST /api/applications/{id}/reply`: body `{message}`. Only for a request in `info_requested`; it becomes `submitted` again and the underwriter sees `reply_note`.

