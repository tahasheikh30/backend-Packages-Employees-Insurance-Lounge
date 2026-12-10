"""Privilege-based access: individual grants with their own scope replace the fixed role.

Revision ID: 0007
Revises: 0006
"""
from pathlib import Path

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0007_privileges.sql").read_text())


def downgrade() -> None:
    # Best effort: the role is rebuilt from the strongest grant a user holds, and the per-company and per-provider
    # lists from their user.manage-free grants. Fine-grained grants that no role can express are lost.
    op.execute("""
    CREATE TABLE user_company_access (
        user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        company_id uuid NOT NULL REFERENCES companies(id),
        granted_by uuid REFERENCES users(id),
        granted_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (user_id, company_id));
    CREATE TABLE user_provider_access (
        user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        provider_id uuid NOT NULL REFERENCES providers(id),
        PRIMARY KEY (user_id, provider_id));
    ALTER TABLE users ADD COLUMN role text;
    UPDATE users u SET role = CASE
        WHEN u.kind = 'employee' THEN 'employee'
        WHEN EXISTS (SELECT 1 FROM user_privileges p
                     WHERE p.user_id = u.id AND p.permission = 'company.manage' AND p.all_targets) THEN 'super_admin'
        WHEN EXISTS (SELECT 1 FROM user_privileges p
                     WHERE p.user_id = u.id AND p.permission = 'privilege.manage') THEN 'group_admin'
        WHEN EXISTS (SELECT 1 FROM user_privileges p
                     WHERE p.user_id = u.id AND (p.permission LIKE 'claim.%' OR p.permission = 'application.review'))
             THEN 'underwriter'
        ELSE 'company_hr' END;
    INSERT INTO user_company_access (user_id, company_id)
        SELECT DISTINCT user_id, company_id FROM user_privilege_targets WHERE company_id IS NOT NULL;
    INSERT INTO user_provider_access (user_id, provider_id)
        SELECT DISTINCT user_id, provider_id FROM user_privilege_targets WHERE provider_id IS NOT NULL;
    ALTER TABLE users ALTER COLUMN role SET NOT NULL;
    ALTER TABLE users ADD CONSTRAINT users_role_check CHECK (role IN ('employee','company_hr','group_admin','underwriter','super_admin'));
    ALTER TABLE users ADD CONSTRAINT users_check CHECK (role <> 'employee' OR person_id IS NOT NULL);
    ALTER TABLE users DROP CONSTRAINT users_employee_person_ck;
    ALTER TABLE users DROP CONSTRAINT users_kind_ck;
    ALTER TABLE users DROP COLUMN kind;
    DROP TABLE user_privilege_targets;
    DROP TABLE user_privileges;
    """)
