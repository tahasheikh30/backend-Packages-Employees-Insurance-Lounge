# Catalogue, pricing and purchase requests

## The model
`providers` (IGI General, IGI Life) own `products`; a product has one **pricing strategy** and many `plans`; a plan has
**terms** (a small fixed shape) and a **rate table** (`plan_rates`). One flat **discount percentage per product**
(effective-dated) turns the gross premium into the employee's net premium. Plans are never deleted, only retired.

| Strategy | Priced by | Used for |
|---|---|---|
| `vehicle_value` | a percentage of vehicle + accessories value; matching `tracker` true/false; optional `round_to` | motor, bike |
| `criteria_fixed` | a fixed amount chosen by matching answers to rate rows; period `year`, `month` or `trip` | handset tiers (monthly), travel (per trip), term life (monthly) |
| `age_band` | per covered person from an age band; age on the next birthday if the plan says so; eligible ages per plan | family health |

A new product normally needs **data only** (a product row, plans, rates through the underwriting API). A genuinely new
way of pricing needs one new `PricingStrategy` class registered in `app/domain/pricing.py`, with tests.

## What an employee does
1. `GET /api/catalogue/products` lists products that have a current plan, with the plan's questions (`inputs`).
2. `POST /api/quotes` prices a plan for them (and chosen dependents). Nothing is saved.
3. `POST /api/applications` with an `Idempotency-Key` header sends the request to underwriting. The price, discount and
   answers are **snapshotted**: later rate or discount changes never alter an existing request.
4. `POST /api/applications/{id}/withdraw` while it is not yet issued (draft, submitted, in review, info requested, approved).

Money is sent as text or integers (`"3200000"`), never floating point; responses give money as text with two decimals.
Payroll frequency must suit the plan: monthly plans deduct monthly, per-trip plans once, yearly plans monthly, quarterly,
half-yearly or annually. `payroll_options` in a quote shows each instalment.

## Details every phone plan asks
Plans in the `device` category (priced by `criteria_fixed`) always ask for the handset's `imei`, whether or not the
plan's terms list it: 15 digits with a valid check digit; spaces and dashes are dropped.

## Family members
Only `health` and `life` plans can cover dependents, and the underwriter decides per plan with the `family_cover` term.
A plan that does not say: health allows them, life does not. A quote or application that names dependents for a plan
that does not allow them is refused. The catalogue reports `family_cover` on each plan.

## Idempotency
Creating an application needs `Idempotency-Key` (8 to 128 characters: letters, digits, `_`, `-`). The first call does the
work; a retry with the same key and the same request returns the stored response (with `Idempotent-Replayed: true`); the
same key with a different request is `409`. Keys are private to each user. A request that fails validation does not use
up its key. Two simultaneous identical requests create exactly one application (tested against a real connection pool).

## Application lifecycle
draft, submitted, in_review, info_requested, approved, rejected, withdrawn, issued. Allowed moves are in
`app/domain/application.py`; every other move is a `409`. Underwriting's review and issue steps are described in POLICIES_AND_PAYROLL.md.

## What underwriters do (`/api/underwriting/*`)
List products and plans of their providers; create plans; edit (with the plan's `version`, so two people cannot overwrite
each other: stale edits are `409`); retire; replace a plan's whole rate table (validated for the strategy: no duplicate
criteria, no overlapping age bands, at most 500 rows); set the flat discount (not in the past; a future date schedules it).
Everything is limited to their provider grants (a super admin has all) and audited.

## Loading the prototype rates
`python -m app.seed --illustrative` loads the rate tables from the concept prototype as **illustrative placeholders**
(36 plans: motor, handset, travel, family health in two variants, term life; bike has no plan until real rates exist).
It only adds what is missing and never overwrites changes made by underwriting. Replace every rate before real use.

## Known limitations
* Pricing uses the date on the server clock; plans take effect on their `effective_from` date.
* Premiums and instalments are computed and shown; the deduction schedule is created when the policy is issued (see POLICIES_AND_PAYROLL.md).
* Health quotes need a date of birth on the employee record (upload column `date_of_birth`) and on dependents.
