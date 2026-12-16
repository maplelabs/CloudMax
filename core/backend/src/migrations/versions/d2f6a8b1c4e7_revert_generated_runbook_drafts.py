"""Revert AI-generated runbook drafts and approval state (PR #101 removal).

This does NOT delete ab41cd29e6f0's migration file -- that revision has
already been applied to some live databases (alembic_version would point at
a file that no longer exists if we removed it, breaking `alembic upgrade`/
`downgrade` for those environments). Instead this is a new forward migration
that chains onto it and performs the equivalent of its own downgrade() logic,
so every environment -- regardless of whether it already ran ab41cd29e6f0 --
ends up at the same schema state via a normal `alembic upgrade head`.

Revision ID: d2f6a8b1c4e7
Revises: ab41cd29e6f0
Create Date: 2026-12-16 00:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d2f6a8b1c4e7"
down_revision: Union[str, Sequence[str], None] = "ab41cd29e6f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE runbooks SET source_type = 'file' WHERE source_type = 'ai_generated'")
    op.drop_column("runbooks", "is_draft")

    # idx_runbooks_confluence_page_id_unique and idx_runbooks_source_type
    # (added by 3939584b27df) both have predicates/columns bound to the
    # runbook_source_type enum. The RENAME + CREATE TYPE + ALTER COLUMN TYPE
    # sequence below swaps in a brand new enum object, which Postgres cannot
    # reconcile against those still-existing index definitions (fails with
    # "operator does not exist: runbook_source_type = runbook_source_type_old").
    # Drop them first and recreate afterwards against the new type.
    op.drop_index('idx_runbooks_confluence_page_id_unique', table_name='runbooks')
    op.drop_index('idx_runbooks_source_type', table_name='runbooks')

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

    op.create_index(
        'idx_runbooks_confluence_page_id_unique',
        'runbooks',
        [sa.literal_column("((source_metadata->>'page_id'))")],
        unique=True,
        postgresql_where=sa.text("source_type = 'confluence' AND source_metadata->>'page_id' IS NOT NULL"),
    )
    op.create_index('idx_runbooks_source_type', 'runbooks', ['source_type'], unique=False)


def downgrade() -> None:
    op.execute("ALTER TYPE runbook_source_type ADD VALUE IF NOT EXISTS 'ai_generated'")
    op.add_column(
        "runbooks",
        sa.Column("is_draft", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
