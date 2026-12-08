"""Add AI-generated runbook drafts and approval state.

Revision ID: ab41cd29e6f0
Revises: 3939584b27df
Create Date: 2026-12-08 10:17:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "ab41cd29e6f0"
down_revision: Union[str, Sequence[str], None] = "3939584b27df"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TYPE runbook_source_type ADD VALUE IF NOT EXISTS 'ai_generated'")
    op.add_column(
        "runbooks",
        sa.Column("is_draft", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.execute("UPDATE runbooks SET source_type = 'file' WHERE source_type = 'ai_generated'")
    op.drop_column("runbooks", "is_draft")
    op.execute("ALTER TYPE runbook_source_type RENAME TO runbook_source_type_old")
    op.execute(
        "CREATE TYPE runbook_source_type AS ENUM "
        "('file', 'confluence', 'github', 'google_docs')"
    )
    op.execute("ALTER TABLE runbooks ALTER COLUMN source_type DROP DEFAULT")
    op.execute(
        "ALTER TABLE runbooks ALTER COLUMN source_type TYPE runbook_source_type "
        "USING source_type::text::runbook_source_type"
    )
    op.execute("ALTER TABLE runbooks ALTER COLUMN source_type SET DEFAULT 'file'")
    op.execute("DROP TYPE runbook_source_type_old")
