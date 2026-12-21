"""Add remediation_step_approvals table

Revision ID: e5f6a7b8c9d0
Revises: c1d2e3f4a5b6
Create Date: 2026-12-21 00:00:00.000000

Phase 2 of the Remediation Steps feature: a real approve/reject audit trail.
One row per (subject_type, subject_id, step_index), upserted only by an
explicit human action via the new approve/reject endpoints -- never written
to by the Remedy Agent or the remediation background job itself.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5f6a7b8c9d0"
down_revision: Union[str, Sequence[str], None] = "c1d2e3f4a5b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "remediation_step_approvals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("subject_type", sa.String(length=20), nullable=False),
        sa.Column("subject_id", sa.Integer(), nullable=False),
        sa.Column("step_index", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("approved_by", sa.String(length=100), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "subject_type", "subject_id", "step_index",
            name="uq_remediation_step_approvals_subject_step",
        ),
    )
    op.create_index(
        op.f("ix_remediation_step_approvals_subject_type"),
        "remediation_step_approvals", ["subject_type"], unique=False,
    )
    op.create_index(
        op.f("ix_remediation_step_approvals_subject_id"),
        "remediation_step_approvals", ["subject_id"], unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_remediation_step_approvals_subject_id"), table_name="remediation_step_approvals")
    op.drop_index(op.f("ix_remediation_step_approvals_subject_type"), table_name="remediation_step_approvals")
    op.drop_table("remediation_step_approvals")
