"""Plan-specific application documents: any well-formed kind.

Revision ID: 0027
Revises: 0026
"""
from pathlib import Path

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0027_plan_documents.sql").read_text())


def downgrade() -> None:
    op.execute("""DELETE FROM application_documents WHERE kind NOT IN ('delivery_order','registration_certificate','cnic_front','cnic_back',
        'passport','picture_1','picture_2','picture_3','picture_4','picture_5','picture_6','picture_7','picture_8');
        ALTER TABLE application_documents DROP CONSTRAINT application_documents_kind_check;
        ALTER TABLE application_documents ADD CONSTRAINT application_documents_kind_check CHECK (kind IN ('delivery_order',
        'registration_certificate','cnic_front','cnic_back','passport','picture_1','picture_2','picture_3','picture_4','picture_5',
        'picture_6','picture_7','picture_8'));""")
