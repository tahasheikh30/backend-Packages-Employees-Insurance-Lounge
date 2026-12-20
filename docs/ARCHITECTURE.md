# Architecture guide

Read this first if you are new to the code. `docs/CONVENTIONS.md` has the rules; this page shows where things live and why.

## The shape
```
HTTP request
  -> app/middleware        rate limit, body limit, security headers, catch-all errors
  -> app/api/routers       parse input (schemas.py), check the permission listed in api/contract.py, call ONE service method
  -> app/services          one use case per method, one transaction (UnitOfWork) per use case
  -> app/repositories      all SQL, every tenant query scoped by AccessScope
  -> app/domain            business rules as plain objects, no framework, no database
app/core                   adapters to the outside: database pool, crypto, PDF, email (Notifier)
app/container.py           the only place that wires concrete classes together
```
Dependencies point inward only. `lint-imports` and `tests/test_architecture.py` fail the build if a layer reaches outward.

## Patterns, and where each one is used
| Pattern | Where | Why |
| --- | --- | --- |
| Strategy | `domain/pricing/strategies.py` (`PricingStrategy` and three subclasses, registered in `STRATEGIES`) | A new way of pricing is one class, never an `if` on the product |
| State machine | `domain/application.py`, `policy.py`, `claim.py`, `deduction.py` | An illegal status change raises a domain error |
| Repository | `repositories/*` | SQL lives in one layer; tenant scoping cannot be forgotten |
| Unit of Work | `repositories/unit_of_work.py` | A use case commits or rolls back as one |
| Port and adapter | `domain/ports.py` (`Clock`, `Notifier`), `core/notifier.py` (SMTP, console, fake) | Real and fake implementations pass the same tests |
| Value object | `domain/money.py` (`Money`), `pricing/model.py` (`Rate`, `MemberInfo`) | Immutable, validated on construction |
| Parameter object | `services/applications.py` (`ApplicationRequest`) | One value travels through the use case instead of ten arguments, and it owns its idempotency fingerprint |
| Composition root | `container.py` | No service builds its own dependencies |
| Outbox | `notifications_outbox` and `services/notifications.py` | An email is queued in the same transaction as the change, sent afterwards |

## The pricing package (`app/domain/pricing/`)
Import from `app.domain.pricing`; the split is internal. Imports go one way, enforced by `lint-imports`.
* `model.py`: `Rate`, `MemberInfo`, `PriceBreakdown`, `select_rate`
* `details.py`: what each product asks besides the rating questions (motor, travel, phone) and how each answer is validated
* `strategies.py`: the maths, one class per way of pricing
* `terms.py`: the checks run when an underwriter saves a plan or its rate table

## Where does a change go?
| I want to... | Change |
| --- | --- |
| Add a product or plan | Data, through the underwriting API (`docs/CATALOGUE.md`) |
| Ask the employee one more thing | `details.py` (what is asked and checked), then `request_summary.py` (how it reads in the email and PDF) and `Apply.tsx` in the frontend |
| Add a way of pricing | A class in `strategies.py`, registered in `STRATEGIES` |
| Add an endpoint | `api/contract.py` first, then router, service, repository (`docs/CONVENTIONS.md`) |
| Add a table | A migration in `migrations/sql` plus its alembic wrapper, and classify it in `tests/test_schema.py` |
| Send a new email | A template in `domain/email_templates.py`, queued through the outbox |
| Put a field in the underwriting PDF | `domain/request_summary.py`; sensitive values go in `sensitive_sections` (PDF only, never the email body) |

## Guardrails that run on every pull request
`ruff` (including complexity of at most 10 per function and security rules), `mypy`, `lint-imports` (three contracts), the full test suite against PostgreSQL, and the generated API docs must be up to date.

## Known debt (honest list)
* Some repository `create` methods take many column arguments (`ApplicationRepository.create` has 11). They map one to one onto an INSERT; a parameter object would help if they grow.
* `ApplicationService.create` still takes its fields as keyword arguments, because the router and several tests call it that way; it builds an `ApplicationRequest` straight away.
* Rate limits are counted per worker process, not across workers.
