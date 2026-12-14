-- Settings an administrator changes in the portal instead of in the deployment: the default underwriting and claims mailboxes and the
-- IGI Securities contact. A row here wins over the environment value; an empty value switches that alert off.
CREATE TABLE system_settings (
    key         text PRIMARY KEY CHECK (key IN ('default_underwriting_email', 'default_claims_email', 'securities_email')),
    value       text NOT NULL DEFAULT '' CHECK (value = '' OR value ~ '^[^@[:space:],;]+@[^@[:space:],;]+\.[^@[:space:],;]+$'),
    updated_by  uuid REFERENCES users(id),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
