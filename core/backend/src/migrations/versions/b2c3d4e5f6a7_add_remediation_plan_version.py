"""Add remediation plan version timestamp (stale-approval protection)

Revision ID: b2c3d4e5f6a7
Revises: f1a2b3c4d5e6
Create Date: 2026-12-21 01:00:00.000000

triages.remediation_generated_at / alert_groups.remediation_generated_at:
stamped by the remediation-generation jobs every time a plan is (re)written.
Exposed to clients as `plan_version` on the GET remediation-steps response,
and accepted back as an optional `plan_version` on the approve/reject
endpoints so a client holding a stale (already-regenerated) plan in its UI
gets a 409 instead of silently attaching its decision to an unrelated new
plan's step at the same index.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, Sequence[str], None] = "f1a2b3c4d5e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("triages", sa.Column("remediation_generated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("alert_groups", sa.Column("remediation_generated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("alert_groups", "remediation_generated_at")
    op.drop_column("triages", "remediation_generated_at")
