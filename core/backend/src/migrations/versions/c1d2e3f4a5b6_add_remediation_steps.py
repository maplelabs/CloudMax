"""Add remediation_steps and remediation_status columns to triages and alert_groups

Revision ID: c1d2e3f4a5b6
Revises: 6aca1dea6791
Create Date: 2026-12-12 00:00:00.000000

Rebased onto 6aca1dea6791 (merge of the three previously-disconnected
alembic heads, #132/#134) instead of d2f6a8b1c4e7 -- d2f6a8b1c4e7 is no
longer the head on main as of this rebase, and leaving this pointed at it
would fork main into two heads again the moment this PR merges.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision: str = "c1d2e3f4a5b6"
down_revision: Union[str, Sequence[str], None] = "6aca1dea6791"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("triages", sa.Column("remediation_steps", JSONB(), nullable=True))
    op.add_column(
        "triages",
        sa.Column("remediation_status", sa.Enum(name="status_enum", create_type=False), nullable=True),
    )
    op.create_index(
        op.f("ix_triages_remediation_status"), "triages", ["remediation_status"], unique=False
    )

    op.add_column("alert_groups", sa.Column("remediation_steps", JSONB(), nullable=True))
    op.add_column("alert_groups", sa.Column("remediation_status", sa.String(length=50), nullable=True))


def downgrade() -> None:
    op.drop_column("alert_groups", "remediation_status")
    op.drop_column("alert_groups", "remediation_steps")

    op.drop_index(op.f("ix_triages_remediation_status"), table_name="triages")
    op.drop_column("triages", "remediation_status")
    op.drop_column("triages", "remediation_steps")
