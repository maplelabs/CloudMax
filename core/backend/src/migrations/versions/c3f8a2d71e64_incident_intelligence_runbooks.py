"""Add incident intelligence and governed runbook lifecycle tables.

Revision ID: c3f8a2d71e64
Revises: ab41cd29e6f0
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql


revision: str = "c3f8a2d71e64"
down_revision: Union[str, Sequence[str], None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # Re-add the 'ai_generated' runbook_source_type enum value. It previously
    # existed (added by ab41cd29e6f0) but was dropped by d2f6a8b1c4e7's revert
    # of the old draft-runbook-generation feature, which rebuilt the enum from
    # scratch without it. This feature's own runbook-proposal-approval flow
    # (server/apis_v1/runbook_proposals.py) persists published runbooks with
    # source_type="ai_generated", so the value must exist again before that
    # code path is usable. This statement used to live in the now-deleted
    # e84c2a91f7d3 merge migration; folded in here now that this migration
    # chains directly onto main's tip instead of merging with it.
    op.execute("ALTER TYPE runbook_source_type ADD VALUE IF NOT EXISTS 'ai_generated'")

    op.create_table(
        "tracked_services",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("current_version", sa.String(length=255), nullable=True),
        sa.Column(
            "deployment_count",
            sa.BigInteger(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("last_deployed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "deployment_count >= 0",
            name="ck_tracked_services_deployment_count",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )

    op.create_table(
        "service_deployments",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("service_id", sa.BigInteger(), nullable=False),
        sa.Column("deployment_id", sa.String(length=255), nullable=False),
        sa.Column("service_version", sa.String(length=255), nullable=False),
        sa.Column(
            "deployed_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["service_id"], ["tracked_services.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "service_id", "deployment_id", name="uq_service_deployments_id"
        ),
    )
    op.create_index(
        "idx_service_deployments_service_deployed_at",
        "service_deployments",
        ["service_id", sa.text("deployed_at DESC")],
    )
    op.execute(
        """
        CREATE FUNCTION update_tracked_service_deployment_stats()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        AS $$
        BEGIN
            UPDATE tracked_services
            SET deployment_count = deployment_count + 1,
                current_version = CASE
                    WHEN last_deployed_at IS NULL
                         OR NEW.deployed_at >= last_deployed_at
                        THEN NEW.service_version
                    ELSE current_version
                END,
                last_deployed_at = GREATEST(
                    COALESCE(last_deployed_at, NEW.deployed_at),
                    NEW.deployed_at
                ),
                updated_at = CURRENT_TIMESTAMP
            WHERE id = NEW.service_id;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_service_deployment_stats
        AFTER INSERT ON service_deployments
        FOR EACH ROW
        EXECUTE FUNCTION update_tracked_service_deployment_stats()
        """
    )

    op.create_table(
        "incidents",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("source_alert_group_id", sa.Integer(), nullable=True),
        sa.Column("service_id", sa.BigInteger(), nullable=True),
        sa.Column("service_name", sa.String(length=255), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="open", nullable=False),
        sa.Column("error_logs", sa.Text(), server_default="", nullable=False),
        sa.Column("root_cause_summary", sa.Text(), nullable=True),
        sa.Column(
            "evidence_collected",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("confidence_level", sa.String(length=16), nullable=True),
        sa.Column("confidence_reasoning", sa.Text(), nullable=True),
        sa.Column(
            "resolution_steps",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "rca_verified",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("rca_verified_by", sa.Integer(), nullable=True),
        sa.Column("rca_verified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("embedding", Vector(1536), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("resolved_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('open', 'investigating', 'resolved')",
            name="ck_incidents_status",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(evidence_collected) = 'array'",
            name="ck_incidents_evidence_array",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(resolution_steps) = 'array'",
            name="ck_incidents_resolution_steps_array",
        ),
        sa.CheckConstraint(
            "confidence_level IS NULL OR confidence_level IN ('High', 'Medium', 'Low')",
            name="ck_incidents_confidence_level",
        ),
        sa.CheckConstraint(
            "(rca_verified = FALSE AND rca_verified_at IS NULL) OR "
            "(rca_verified = TRUE AND rca_verified_at IS NOT NULL)",
            name="ck_incidents_verified_rca",
        ),
        sa.CheckConstraint(
            "(status = 'resolved' AND resolved_at IS NOT NULL) OR status <> 'resolved'",
            name="ck_incidents_resolved_at",
        ),
        sa.ForeignKeyConstraint(
            ["rca_verified_by"], ["users.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["service_id"], ["tracked_services.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["source_alert_group_id"], ["alert_groups.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_alert_group_id"),
    )
    op.create_index(
        "idx_incidents_status_service", "incidents", ["status", "service_id"]
    )
    op.create_index(
        "idx_incidents_resolved_at",
        "incidents",
        ["resolved_at"],
        postgresql_where=sa.text("status = 'resolved'"),
    )
    op.create_index(
        "idx_incidents_embedding_hnsw",
        "incidents",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_where=sa.text("status = 'resolved' AND embedding IS NOT NULL"),
    )

    op.create_table(
        "incident_alerts",
        sa.Column("incident_id", sa.BigInteger(), nullable=False),
        sa.Column("alert_id", sa.Integer(), nullable=False),
        sa.Column(
            "linked_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["alert_id"], ["alerts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["incident_id"], ["incidents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("incident_id", "alert_id"),
    )
    op.create_index("idx_incident_alerts_alert_id", "incident_alerts", ["alert_id"])

    op.create_table(
        "incident_timeline_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("incident_id", sa.BigInteger(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column(
            "occurred_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "jsonb_typeof(details) = 'object'",
            name="ck_incident_timeline_details_object",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["incident_id"], ["incidents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_incident_timeline_incident_time",
        "incident_timeline_events",
        ["incident_id", "occurred_at", "id"],
    )

    op.create_table(
        "incident_outbox_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("incident_id", sa.BigInteger(), nullable=False),
        sa.Column("event_key", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=96), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "available_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("processed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "event_type = 'incident.resolved_with_verified_rca'",
            name="ck_incident_outbox_event_type",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(payload) = 'object'",
            name="ck_incident_outbox_payload",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_incident_outbox_attempt_count"),
        sa.ForeignKeyConstraint(["incident_id"], ["incidents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_key"),
    )
    op.create_index(
        "idx_incident_outbox_pending",
        "incident_outbox_events",
        ["available_at", "id"],
        postgresql_where=sa.text("processed_at IS NULL"),
    )

    op.add_column(
        "runbooks",
        sa.Column("service_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_runbooks_service_id",
        "runbooks",
        "tracked_services",
        ["service_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "runbooks",
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column(
        "runbooks",
        sa.Column(
            "needs_review",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column("runbooks", sa.Column("review_reason", sa.Text(), nullable=True))
    op.add_column(
        "runbooks", sa.Column("last_used_at", sa.TIMESTAMP(timezone=True), nullable=True)
    )
    op.add_column(
        "runbooks",
        sa.Column(
            "usage_count",
            sa.BigInteger(),
            server_default="0",
            nullable=False,
        ),
    )
    op.add_column(
        "runbooks",
        sa.Column(
            "last_verified_at",
            sa.TIMESTAMP(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "runbooks",
        sa.Column(
            "last_verified_deployment_count",
            sa.BigInteger(),
            server_default="0",
            nullable=False,
        ),
    )
    op.add_column(
        "runbooks",
        sa.Column(
            "significant_deployment_threshold",
            sa.Integer(),
            server_default="5",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_runbooks_usage_count", "runbooks", "usage_count >= 0"
    )
    op.create_check_constraint(
        "ck_runbooks_verified_deployment_count",
        "runbooks",
        "last_verified_deployment_count >= 0",
    )
    op.create_check_constraint(
        "ck_runbooks_deployment_threshold",
        "runbooks",
        "significant_deployment_threshold > 0",
    )
    op.create_index("idx_runbooks_service_id", "runbooks", ["service_id"])
    op.create_index(
        "idx_runbooks_review_queue",
        "runbooks",
        ["needs_review", "updated_at"],
        postgresql_where=sa.text("is_active = true"),
    )
    op.drop_index("idx_runbooks_embedding_hnsw", table_name="runbooks")
    op.create_index(
        "idx_runbooks_embedding_hnsw",
        "runbooks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_where=sa.text(
            "embedding IS NOT NULL AND is_active = true"
        ),
    )

    op.create_table(
        "runbook_proposals",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("proposal_type", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("runbook_id", sa.Integer(), nullable=True),
        sa.Column("source_incident_id", sa.BigInteger(), nullable=True),
        sa.Column("proposed_title", sa.String(length=255), nullable=False),
        sa.Column("problem_summary", sa.Text(), nullable=False),
        sa.Column("proposed_content", sa.Text(), nullable=False),
        sa.Column("previous_content", sa.Text(), nullable=True),
        sa.Column("content_diff", sa.Text(), nullable=True),
        sa.Column("similarity_score", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("change_summary", sa.Text(), nullable=True),
        sa.Column("review_reason", sa.Text(), nullable=True),
        sa.Column("base_version_number", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("reviewed_by", sa.Integer(), nullable=True),
        sa.Column("reviewed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "proposal_type IN ('NEW', 'UPDATE', 'REVIEW')",
            name="ck_runbook_proposals_type",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="ck_runbook_proposals_status",
        ),
        sa.CheckConstraint(
            "(proposal_type = 'NEW' AND runbook_id IS NULL) OR "
            "(proposal_type IN ('UPDATE', 'REVIEW') AND runbook_id IS NOT NULL)",
            name="ck_runbook_proposals_target",
        ),
        sa.CheckConstraint(
            "(status = 'pending' AND reviewed_at IS NULL) OR "
            "(status <> 'pending' AND reviewed_at IS NOT NULL)",
            name="ck_runbook_proposals_reviewed_at",
        ),
        sa.CheckConstraint(
            "similarity_score IS NULL OR similarity_score BETWEEN 0 AND 1",
            name="ck_runbook_proposals_similarity",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["users.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["runbook_id"], ["runbooks.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_incident_id"], ["incidents.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_runbook_proposals_queue",
        "runbook_proposals",
        ["status", sa.text("created_at DESC")],
    )
    op.create_index(
        "idx_runbook_proposals_source_incident",
        "runbook_proposals",
        ["source_incident_id"],
        postgresql_where=sa.text("source_incident_id IS NOT NULL"),
    )
    op.create_index(
        "idx_runbook_proposals_runbook",
        "runbook_proposals",
        ["runbook_id"],
        postgresql_where=sa.text("runbook_id IS NOT NULL"),
    )
    op.create_index(
        "idx_runbook_proposals_one_pending_review",
        "runbook_proposals",
        ["runbook_id"],
        unique=True,
        postgresql_where=sa.text(
            "proposal_type = 'REVIEW' AND status = 'pending'"
        ),
    )

    op.create_table(
        "runbook_versions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("runbook_id", sa.Integer(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("change_summary", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("approved_by", sa.Integer(), nullable=False),
        sa.Column("approved_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("source_proposal_id", sa.BigInteger(), nullable=True),
        sa.Column("restored_from_version_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("version_number > 0", name="ck_runbook_versions_number"),
        sa.ForeignKeyConstraint(
            ["approved_by"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["restored_from_version_id"],
            ["runbook_versions.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["runbook_id"], ["runbooks.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_proposal_id"], ["runbook_proposals.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "runbook_id", "version_number", name="uq_runbook_versions_number"
        ),
        sa.UniqueConstraint("source_proposal_id"),
    )
    op.create_index(
        "idx_runbook_versions_history",
        "runbook_versions",
        ["runbook_id", sa.text("version_number DESC")],
    )
    op.execute(
        """
        CREATE FUNCTION reject_runbook_version_mutation()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'runbook_versions snapshots are immutable';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_runbook_versions_immutable
        BEFORE UPDATE OR DELETE ON runbook_versions
        FOR EACH ROW
        EXECUTE FUNCTION reject_runbook_version_mutation()
        """
    )
    op.create_foreign_key(
        "fk_runbook_proposals_base_version",
        "runbook_proposals",
        "runbook_versions",
        ["runbook_id", "base_version_number"],
        ["runbook_id", "version_number"],
        ondelete="RESTRICT",
    )

    op.create_table(
        "runbook_usage_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("runbook_id", sa.Integer(), nullable=False),
        sa.Column("incident_id", sa.BigInteger(), nullable=True),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=255), nullable=True),
        sa.Column(
            "used_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event_type IN ('view', 'incident_link')",
            name="ck_runbook_usage_events_type",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"], ["incidents.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["runbook_id"], ["runbooks.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index(
        "idx_runbook_usage_events_runbook_time",
        "runbook_usage_events",
        ["runbook_id", sa.text("used_at DESC")],
    )
    op.create_index(
        "idx_runbook_usage_events_incident",
        "runbook_usage_events",
        ["incident_id"],
        postgresql_where=sa.text("incident_id IS NOT NULL"),
    )
    op.execute(
        """
        CREATE FUNCTION update_runbook_usage_stats()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        AS $$
        BEGIN
            UPDATE runbooks
            SET usage_count = usage_count + 1,
                last_used_at = GREATEST(
                    COALESCE(last_used_at, NEW.used_at),
                    NEW.used_at
                )
            WHERE id = NEW.runbook_id;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_runbook_usage_stats
        AFTER INSERT ON runbook_usage_events
        FOR EACH ROW
        EXECUTE FUNCTION update_runbook_usage_stats()
        """
    )

    # Master on/off switch for the whole incident-intelligence feature, same
    # pattern as alert_grouping_enabled / remediation_generation_enabled.
    # Defaults OFF (unlike remediation's default-on): this is a brand-new,
    # unreviewed feature, not an established one being extended.
    op.add_column(
        "app_config",
        sa.Column("incident_intelligence_enabled", sa.Boolean(), server_default="false", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("app_config", "incident_intelligence_enabled")

    op.execute("DROP TRIGGER IF EXISTS trg_runbook_usage_stats ON runbook_usage_events")
    op.execute("DROP FUNCTION IF EXISTS update_runbook_usage_stats()")
    op.drop_table("runbook_usage_events")

    op.drop_constraint(
        "fk_runbook_proposals_base_version",
        "runbook_proposals",
        type_="foreignkey",
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_runbook_versions_immutable ON runbook_versions"
    )
    op.execute("DROP FUNCTION IF EXISTS reject_runbook_version_mutation()")
    op.drop_table("runbook_versions")
    op.drop_table("runbook_proposals")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_service_deployment_stats ON service_deployments"
    )
    op.execute("DROP FUNCTION IF EXISTS update_tracked_service_deployment_stats()")
    op.drop_table("incident_outbox_events")
    op.drop_table("incident_timeline_events")
    op.drop_table("incident_alerts")
    op.drop_table("incidents")

    op.drop_index("idx_runbooks_embedding_hnsw", table_name="runbooks")
    op.create_index(
        "idx_runbooks_embedding_hnsw",
        "runbooks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_l2_ops"},
    )
    op.drop_index("idx_runbooks_review_queue", table_name="runbooks")
    op.drop_index("idx_runbooks_service_id", table_name="runbooks")
    op.drop_constraint("ck_runbooks_deployment_threshold", "runbooks", type_="check")
    op.drop_constraint(
        "ck_runbooks_verified_deployment_count", "runbooks", type_="check"
    )
    op.drop_constraint("ck_runbooks_usage_count", "runbooks", type_="check")
    op.drop_column("runbooks", "significant_deployment_threshold")
    op.drop_column("runbooks", "last_verified_deployment_count")
    op.drop_column("runbooks", "last_verified_at")
    op.drop_column("runbooks", "usage_count")
    op.drop_column("runbooks", "last_used_at")
    op.drop_column("runbooks", "review_reason")
    op.drop_column("runbooks", "needs_review")
    op.drop_column("runbooks", "is_active")
    op.drop_constraint("fk_runbooks_service_id", "runbooks", type_="foreignkey")
    op.drop_column("runbooks", "service_id")

    op.drop_table("service_deployments")
    op.drop_table("tracked_services")
