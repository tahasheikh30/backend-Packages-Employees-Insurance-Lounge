# Privileges

See `docs/SCOPE_MATRIX.md` for the generated list of permissions and what each preset starts with.

## How access is decided

Every request loads the caller's grants from `user_privileges` and `user_privilege_targets`, so a change takes effect on the next request. A grant is a permission with a scope:

| Scope kind | Meaning | Example |
|---|---|---|
| company | every company, or a list of them | `deduction.approve` for company A |
| provider | every provider, or a list of them | `plan.manage` for IGI General |
| none | held or not held | `user.manage` |
| self | the caller's own records, never granted | `claim.read_own` |

## Managing it

- `GET /api/admin/permissions` lists what can be granted and the presets.
- `POST /api/admin/users` creates a staff account from a `preset` (with `company_ids` or `provider_ids` where it needs them) or from an explicit `privileges` list.
- `GET` and `PUT /api/admin/users/{id}/privileges` read and replace an account's privileges. The body is `{"privileges": [{"permission": "deduction.approve", "everything": false, "ids": ["<company id>"]}]}`.

Rules are in `docs/DECISIONS.md` items 53 to 57.

## Example

Approve deductions for company A, export payroll for company B:

```json
{"privileges": [
  {"permission": "deduction.approve", "ids": ["<company A>"]},
  {"permission": "payroll.export", "ids": ["<company B>"]}
]}
```
