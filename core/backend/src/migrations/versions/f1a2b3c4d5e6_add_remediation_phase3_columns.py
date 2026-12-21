"""Phase 3 remediation: feature flag + dedicated cost columns

Revision ID: f1a2b3c4d5e6
Revises: e5f6a7b8c9d0
Create Date: 2026-12-21 00:00:00.000000

- app_config.remediation_generation_enabled: master on/off switch for the
  Remedy Agent, same pattern as alert_grouping_enabled / automatic_triage.
- triages.remediation_tokens_used / remediation_price_usd and
  alert_groups.remediation_tokens_used / remediation_price_usd: the Remedy
  Agent's own LLM cost was previously folded into the parent triage/group's
  tokens_used/price_usd (so it wasn't invisible to Overview stats), which
  made it impossible to see RCA cost vs. remediation cost separately. Now
  tracked in their own columns; tokens_used/price_usd keep accumulating the
  combined total for backward compatibility with existing stats queries.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f1a2b3c4d5e6"
down_revision: Union[str, Sequence[str], None] = "e5f6a7b8c9d0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "app_config",
        sa.Column("remediation_generation_enabled", sa.Boolean(), server_default="true", nullable=False),
    )

    op.add_column("triages", sa.Column("remediation_tokens_used", sa.Integer(), nullable=True))
    op.add_column("triages", sa.Column("remediation_price_usd", sa.Numeric(10, 4), nullable=True))

    op.add_column("alert_groups", sa.Column("remediation_tokens_used", sa.Integer(), nullable=True))
    op.add_column("alert_groups", sa.Column("remediation_price_usd", sa.Numeric(10, 4), nullable=True))


def downgrade() -> None:
    op.drop_column("alert_groups", "remediation_price_usd")
    op.drop_column("alert_groups", "remediation_tokens_used")

    op.drop_column("triages", "remediation_price_usd")
    op.drop_column("triages", "remediation_tokens_used")

    op.drop_column("app_config", "remediation_generation_enabled")
