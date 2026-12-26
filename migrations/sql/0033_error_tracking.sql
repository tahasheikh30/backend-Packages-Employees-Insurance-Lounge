-- Failures from the server and the browser, one row per distinct fault. No request bodies, addresses or account ids are kept.
CREATE TABLE error_reports (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    fingerprint  text NOT NULL UNIQUE,
    source       text NOT NULL CHECK (source IN ('server', 'browser')),
    kind         text NOT NULL,
    message      text NOT NULL,
    location     text NOT NULL,
    stack        text NOT NULL,
    occurrences  bigint NOT NULL DEFAULT 1,
    first_seen   timestamptz NOT NULL,
    last_seen    timestamptz NOT NULL,
    notified_at  timestamptz,
    resolved_at  timestamptz,
    resolved_by  uuid REFERENCES users(id)
);
CREATE INDEX error_reports_recent_idx ON error_reports ((resolved_at IS NOT NULL), last_seen DESC);

-- Who is told about a new fault, saved in the portal like the other shared mailboxes.
ALTER TABLE system_settings DROP CONSTRAINT system_settings_key_check;
ALTER TABLE system_settings ADD CONSTRAINT system_settings_key_check
    CHECK (key IN ('default_underwriting_email', 'default_claims_email', 'securities_email', 'errors_email'));

-- The new permissions go to the existing super admins only: they are the ones who hold security.manage.
INSERT INTO user_privileges (user_id, permission, all_targets)
SELECT s.user_id, p, true FROM user_privileges s, unnest(ARRAY['error.read', 'error.manage']) AS p
WHERE s.permission = 'security.manage' AND s.all_targets
ON CONFLICT DO NOTHING;
