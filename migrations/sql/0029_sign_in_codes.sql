-- Whether the emailed sign-in code is asked for, per kind of account. No row means it is, so it is only ever off on purpose.
CREATE TABLE sign_in_code_rules (
    kind        text PRIMARY KEY CHECK (kind IN ('employee', 'staff')),
    required    boolean NOT NULL,
    updated_by  uuid NOT NULL REFERENCES users(id),
    updated_at  timestamptz NOT NULL
);

-- The new permission goes to the existing super admins and nobody else: only that preset holds company.manage with the other two.
INSERT INTO user_privileges (user_id, permission, all_targets)
SELECT user_id, 'security.manage', true FROM user_privileges
WHERE permission IN ('company.manage', 'privilege.manage', 'user.manage') AND all_targets
GROUP BY user_id HAVING count(*) = 3
ON CONFLICT DO NOTHING;
