-- Each provider (General, Life) has its own underwriting and claims mailbox for the alert emails.
-- Empty means the provider has no mailbox of its own and the default from the settings (if any) is used.

ALTER TABLE providers ADD COLUMN underwriting_email text NOT NULL DEFAULT '' CHECK (underwriting_email = '' OR underwriting_email ~ '^[^@[:space:],;]+@[^@[:space:],;]+\.[^@[:space:],;]+$');
ALTER TABLE providers ADD COLUMN claims_email text NOT NULL DEFAULT '' CHECK (claims_email = '' OR claims_email ~ '^[^@[:space:],;]+@[^@[:space:],;]+\.[^@[:space:],;]+$');

-- New permissions: whoever can manage privileges for everything (group admins and super admins) may manage providers.
INSERT INTO user_privileges (user_id, permission, all_targets)
SELECT p.user_id, x, true FROM user_privileges p, unnest(ARRAY['provider.read','provider.manage']) AS x
WHERE p.permission = 'privilege.manage' AND p.all_targets
ON CONFLICT DO NOTHING;
