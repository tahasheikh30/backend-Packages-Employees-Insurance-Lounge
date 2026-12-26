"""PostgreSQL row level security on the tables that hold employees' data.

Revision ID: 0031
Revises: 0030
"""
from pathlib import Path

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0031_row_level_security.sql").read_text())


def downgrade() -> None:
    op.execute("""
        DO $$ DECLARE r record; BEGIN
            FOR r IN SELECT tablename, policyname FROM pg_policies WHERE schemaname = current_schema() LOOP
                EXECUTE format('DROP POLICY %I ON %I', r.policyname, r.tablename);
                EXECUTE format('ALTER TABLE %I DISABLE ROW LEVEL SECURITY', r.tablename);
                EXECUTE format('ALTER TABLE %I NO FORCE ROW LEVEL SECURITY', r.tablename);
            END LOOP;
        END $$;
        DROP FUNCTION app_employments(), app_companies(), app_person(), app_sees_all();
    """)
