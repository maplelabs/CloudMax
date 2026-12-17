"""Merge incident intelligence schema with the runbook-draft rollback.

Revision ID: e84c2a91f7d3
Revises: c3f8a2d71e64, d2f6a8b1c4e7
"""
from typing import Sequence, Union

from alembic import op


revision: str = "e84c2a91f7d3"
down_revision: Union[str, Sequence[str], None] = (
    "c3f8a2d71e64",
    "d2f6a8b1c4e7",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TYPE runbook_source_type "
        "ADD VALUE IF NOT EXISTS 'ai_generated'"
    )
    op.execute("DROP INDEX IF EXISTS idx_runbooks_embedding_hnsw")
    op.execute(
        """
        CREATE INDEX idx_runbooks_embedding_hnsw
        ON runbooks USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64)
        WHERE embedding IS NOT NULL AND is_active = true
        """
    )
    op.execute("DROP INDEX IF EXISTS idx_runbooks_review_queue")
    op.execute(
        """
        CREATE INDEX idx_runbooks_review_queue
        ON runbooks (needs_review, updated_at)
        WHERE is_active = true
        """
    )


def downgrade() -> None:
    pass
