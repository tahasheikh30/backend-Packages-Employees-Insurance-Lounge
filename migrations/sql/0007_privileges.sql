-- Privilege-based access: replaces the fixed role on each user with individual grants.
-- A grant is one permission plus its own scope (all companies/providers, or a list). This file is a frozen snapshot
-- of what each old role was allowed, so the migrated accounts keep exactly their current access.

ALTER TABLE users ADD COLUMN kind text;
UPDATE users SET kind = CASE WHEN role = 'employee' THEN 'employee' ELSE 'staff' END;
ALTER TABLE users ALTER COLUMN kind SET NOT NULL;
ALTER TABLE users ADD CONSTRAINT users_kind_ck CHECK (kind IN ('employee','staff'));
ALTER TABLE users ADD CONSTRAINT users_employee_person_ck CHECK (kind <> 'employee' OR person_id IS NOT NULL);

CREATE TABLE user_privileges (
    user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    permission   text NOT NULL,
    all_targets  boolean NOT NULL,                 -- every company / provider (or, for a global permission, simply held)
    granted_by   uuid REFERENCES users(id),
    granted_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, permission)
);

-- When all_targets is false: the companies or providers this one permission is limited to.
CREATE TABLE user_privilege_targets (
    user_id      uuid NOT NULL,
    permission   text NOT NULL,
    company_id   uuid REFERENCES companies(id),
    provider_id  uuid REFERENCES providers(id),
    FOREIGN KEY (user_id, permission) REFERENCES user_privileges (user_id, permission) ON DELETE CASCADE,
    CHECK ((company_id IS NULL) <> (provider_id IS NULL))
);
CREATE UNIQUE INDEX user_privilege_targets_company_uq ON user_privilege_targets (user_id, permission, company_id) WHERE company_id IS NOT NULL;
CREATE UNIQUE INDEX user_privilege_targets_provider_uq ON user_privilege_targets (user_id, permission, provider_id) WHERE provider_id IS NOT NULL;
CREATE INDEX user_privilege_targets_company_idx ON user_privilege_targets (company_id) WHERE company_id IS NOT NULL;
CREATE INDEX user_privilege_targets_provider_idx ON user_privilege_targets (provider_id) WHERE provider_id IS NOT NULL;
CREATE INDEX user_privileges_permission_idx ON user_privileges (permission);

-- company_hr: the HR permissions, limited to the companies they were granted (none granted: nothing to carry over)
INSERT INTO user_privileges (user_id, permission, all_targets)
SELECT u.id, p, false FROM users u, unnest(ARRAY['employment.read','employment.manage','enrollment.read','deduction.read','deduction.approve','deduction.reconcile','payroll.export','payroll.format_read','payroll.format_manage']) AS p
WHERE u.role = 'company_hr' AND EXISTS (SELECT 1 FROM user_company_access a WHERE a.user_id = u.id);
INSERT INTO user_privilege_targets (user_id, permission, company_id)
SELECT u.id, p, a.company_id FROM users u JOIN user_company_access a ON a.user_id = u.id, unnest(ARRAY['employment.read','employment.manage','enrollment.read','deduction.read','deduction.approve','deduction.reconcile','payroll.export','payroll.format_read','payroll.format_manage']) AS p
WHERE u.role = 'company_hr';

-- underwriter: the underwriting permissions, limited to their providers
INSERT INTO user_privileges (user_id, permission, all_targets)
SELECT u.id, p, false FROM users u, unnest(ARRAY['application.read','application.review','policy.issue','plan.read','plan.manage','discount.manage','claim.read','claim.process']) AS p
WHERE u.role = 'underwriter' AND EXISTS (SELECT 1 FROM user_provider_access a WHERE a.user_id = u.id);
INSERT INTO user_privilege_targets (user_id, permission, provider_id)
SELECT u.id, p, a.provider_id FROM users u JOIN user_provider_access a ON a.user_id = u.id, unnest(ARRAY['application.read','application.review','policy.issue','plan.read','plan.manage','discount.manage','claim.read','claim.process']) AS p
WHERE u.role = 'underwriter';

-- group admin: the HR permissions for every company, plus audit and the administration of accounts and privileges
INSERT INTO user_privileges (user_id, permission, all_targets)
SELECT u.id, p, true FROM users u, unnest(ARRAY['employment.read','employment.manage','enrollment.read','deduction.read','deduction.approve','deduction.reconcile','payroll.export','payroll.format_read','payroll.format_manage','audit.read','user.read','user.manage','company.read','integration.read','integration.manage','privilege.read','privilege.manage']) AS p WHERE u.role = 'group_admin';

-- super admin: everything that can be granted
INSERT INTO user_privileges (user_id, permission, all_targets)
SELECT u.id, p, true FROM users u, unnest(ARRAY['application.read','application.review','audit.read','catalogue.read','claim.process','claim.read','company.manage','company.read','deduction.approve','deduction.read','deduction.reconcile','discount.manage','employee_account.manage','employment.manage','employment.read','enrollment.read','integration.manage','integration.read','payroll.export','payroll.format_manage','payroll.format_read','plan.manage','plan.read','policy.issue','privilege.manage','privilege.read','user.manage','user.read']) AS p WHERE u.role = 'super_admin';

-- every staff account may browse the catalogue
INSERT INTO user_privileges (user_id, permission, all_targets)
SELECT u.id, 'catalogue.read', true FROM users u
WHERE u.role IN ('company_hr', 'group_admin', 'underwriter')
  AND NOT EXISTS (SELECT 1 FROM user_privileges x WHERE x.user_id = u.id AND x.permission = 'catalogue.read');

DROP TABLE user_company_access;
DROP TABLE user_provider_access;
ALTER TABLE users DROP CONSTRAINT users_check;
ALTER TABLE users DROP COLUMN role;
