# Authentication and sessions

## Sign-in (two steps, every role)
1. `POST /api/auth/login` with `identifier` (work email, username, or employee number) and `password`.
   Right credentials: a six-digit code is emailed and a `challenge_id` returned. Anything else (wrong password, unknown
   account, locked account, deactivated account) answers the same `401`.
2. `POST /api/auth/otp/verify` with `challenge_id` and `code`: returns the session token.

A temporary password (new account or admin reset) works for step 1 and 2, but the session may then only change the
password (`403 password_change_required` elsewhere).

## Codes
Six digits from a secure random source, stored only as a keyed hash bound to the challenge. Valid 10 minutes, single use,
5 attempts, a new code replaces the previous one, at least 60 s between resends, at most 5 per hour per account.
Delivery goes through the outbox; the code is removed from the outbox as soon as the email is sent.

## Lockout (per account, never per address)
5 failures lock the account for 15 minutes. Wrong passwords, wrong codes and wrong current passwords in the
change-password form all count toward the same account counter. One person's failures never lock a colleague behind the
same office address (ATT-11 of the Attendance app, designed out). A separate per-IP rate limit (60 requests a minute on
`/api/auth/*`, 2,000 overall) only slows scripted abuse.

## Sessions
Token = identity + password fingerprint + issue time; role and grants are read from the database on every request.
A session ends when: the token expires (12 h), the user signs out, the account is deactivated, or the password changes
(fingerprint no longer matches). Signing out ends every session of that account.

## Password reset
`POST /api/auth/password/forgot` always answers the same. `POST /api/auth/password/reset` needs the emailed code and a
new password; a weak password is refused without spending the code. Ends every older session.

## Password rules
At least 10 characters, a letter and a digit, no control characters, at most 72 bytes (bcrypt's limit), not containing the
username, different from the current one. Temporary passwords are 12 characters from an alphabet without look-alikes.

## Who may manage accounts
Group admin: company-HR accounts and their company grants. Super admin: every account. Employee accounts are created from
the employee master. Nobody can deactivate themselves; the last active super admin cannot be deactivated.

## Known limitations
* Login lockout state is in the database (safe with several workers); the per-IP rate limiter is in memory (one process).
* `forgot` for an unknown account is faster than for a real one (no database writes); the response is identical.
* Email is the only code channel for now; SMS or an authenticator can be added behind the `Notifier` port.
