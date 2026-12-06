-- A token is valid only if it was issued at or after this moment. Logout, password change,
-- password reset and deactivation set it to now(), which ends every session of that account.
ALTER TABLE users ADD COLUMN sessions_valid_after timestamptz NOT NULL DEFAULT now();
