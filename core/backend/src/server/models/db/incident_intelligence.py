from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP

from .base import Base, TimestampMixin


class TrackedService(TimestampMixin, Base):
    __tablename__ = "tracked_services"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False, unique=True)
    current_version = Column(String(255), nullable=True)
    deployment_count = Column(BigInteger, nullable=False, server_default="0")
    last_deployed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    __table_args__ = (
        CheckConstraint("deployment_count >= 0", name="ck_tracked_services_deployment_count"),
    )


class ServiceDeployment(Base):
    __tablename__ = "service_deployments"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    service_id = Column(
        BigInteger,
        ForeignKey("tracked_services.id", ondelete="RESTRICT"),
        nullable=False,
    )
    deployment_id = Column(String(255), nullable=False)
    service_version = Column(String(255), nullable=False)
    deployed_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        UniqueConstraint("service_id", "deployment_id", name="uq_service_deployments_id"),
        Index(
            "idx_service_deployments_service_deployed_at",
            "service_id",
            text("deployed_at DESC"),
        ),
    )


class Incident(TimestampMixin, Base):
    __tablename__ = "incidents"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    source_alert_group_id = Column(
        Integer,
        ForeignKey("alert_groups.id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
    )
    service_id = Column(
        BigInteger,
        ForeignKey("tracked_services.id", ondelete="SET NULL"),
        nullable=True,
    )
    service_name = Column(String(255), nullable=False)
    title = Column(String(500), nullable=False)
    status = Column(String(32), nullable=False, server_default="open")
    error_logs = Column(Text, nullable=False, server_default="")
    root_cause_summary = Column(Text, nullable=True)
    evidence_collected = Column(
        JSONB, nullable=False, server_default="[]"
    )
    confidence_level = Column(String(16), nullable=True)
    confidence_reasoning = Column(Text, nullable=True)
    resolution_steps = Column(JSONB, nullable=False, server_default="[]")
    rca_verified = Column(Boolean, nullable=False, server_default="false")
    rca_verified_by = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    rca_verified_at = Column(TIMESTAMP(timezone=True), nullable=True)
    embedding = Column(Vector(1536), nullable=True)
    resolved_at = Column(TIMESTAMP(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'investigating', 'resolved')",
            name="ck_incidents_status",
        ),
        CheckConstraint(
            "jsonb_typeof(evidence_collected) = 'array'",
            name="ck_incidents_evidence_array",
        ),
        CheckConstraint(
            "jsonb_typeof(resolution_steps) = 'array'",
            name="ck_incidents_resolution_steps_array",
        ),
        CheckConstraint(
            "confidence_level IS NULL OR confidence_level IN ('High', 'Medium', 'Low')",
            name="ck_incidents_confidence_level",
        ),
        CheckConstraint(
            "(rca_verified = FALSE AND rca_verified_at IS NULL) OR "
            "(rca_verified = TRUE AND rca_verified_at IS NOT NULL)",
            name="ck_incidents_verified_rca",
        ),
        CheckConstraint(
            "(status = 'resolved' AND resolved_at IS NOT NULL) OR status <> 'resolved'",
            name="ck_incidents_resolved_at",
        ),
        Index("idx_incidents_status_service", "status", "service_id"),
        Index(
            "idx_incidents_resolved_at",
            "resolved_at",
            postgresql_where=text("status = 'resolved'"),
        ),
        Index(
            "idx_incidents_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_where=text("status = 'resolved' AND embedding IS NOT NULL"),
        ),
    )


class IncidentAlert(Base):
    __tablename__ = "incident_alerts"

    incident_id = Column(
        BigInteger,
        ForeignKey("incidents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    alert_id = Column(
        Integer,
        ForeignKey("alerts.id", ondelete="CASCADE"),
        primary_key=True,
    )
    linked_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("idx_incident_alerts_alert_id", "alert_id"),)


class IncidentTimelineEvent(Base):
    __tablename__ = "incident_timeline_events"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    incident_id = Column(
        BigInteger,
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_type = Column(String(64), nullable=False)
    description = Column(Text, nullable=False)
    details = Column(JSONB, nullable=False, server_default="{}")
    actor_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    occurred_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint(
            "jsonb_typeof(details) = 'object'",
            name="ck_incident_timeline_details_object",
        ),
        Index(
            "idx_incident_timeline_incident_time",
            "incident_id",
            "occurred_at",
            "id",
        ),
    )


class IncidentOutboxEvent(Base):
    __tablename__ = "incident_outbox_events"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    incident_id = Column(
        BigInteger,
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_key = Column(String(255), nullable=False, unique=True)
    event_type = Column(String(96), nullable=False)
    payload = Column(JSONB, nullable=False, server_default="{}")
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    available_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    processed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    attempt_count = Column(Integer, nullable=False, server_default="0")
    last_error = Column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "event_type = 'incident.resolved_with_verified_rca'",
            name="ck_incident_outbox_event_type",
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="ck_incident_outbox_payload"),
        CheckConstraint("attempt_count >= 0", name="ck_incident_outbox_attempt_count"),
        Index(
            "idx_incident_outbox_pending",
            "available_at",
            "id",
            postgresql_where=text("processed_at IS NULL"),
        ),
    )


class RunbookProposal(TimestampMixin, Base):
    __tablename__ = "runbook_proposals"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    proposal_type = Column(String(16), nullable=False)
    status = Column(String(16), nullable=False, server_default="pending")
    runbook_id = Column(
        Integer, ForeignKey("runbooks.id", ondelete="RESTRICT"), nullable=True
    )
    source_incident_id = Column(
        BigInteger, ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True
    )
    proposed_title = Column(String(255), nullable=False)
    problem_summary = Column(Text, nullable=False)
    proposed_content = Column(Text, nullable=False)
    previous_content = Column(Text, nullable=True)
    content_diff = Column(Text, nullable=True)
    similarity_score = Column(Numeric(5, 4), nullable=True)
    change_summary = Column(Text, nullable=True)
    review_reason = Column(Text, nullable=True)
    base_version_number = Column(Integer, nullable=True)
    created_by = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_by = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    rejection_reason = Column(Text, nullable=True)
    __table_args__ = (
        CheckConstraint(
            "proposal_type IN ('NEW', 'UPDATE', 'REVIEW')",
            name="ck_runbook_proposals_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="ck_runbook_proposals_status",
        ),
        CheckConstraint(
            "(proposal_type = 'NEW' AND runbook_id IS NULL) OR "
            "(proposal_type IN ('UPDATE', 'REVIEW') AND runbook_id IS NOT NULL)",
            name="ck_runbook_proposals_target",
        ),
        CheckConstraint(
            "(status = 'pending' AND reviewed_at IS NULL) OR "
            "(status <> 'pending' AND reviewed_at IS NOT NULL)",
            name="ck_runbook_proposals_reviewed_at",
        ),
        CheckConstraint(
            "similarity_score IS NULL OR similarity_score BETWEEN 0 AND 1",
            name="ck_runbook_proposals_similarity",
        ),
        ForeignKeyConstraint(
            ["runbook_id", "base_version_number"],
            ["runbook_versions.runbook_id", "runbook_versions.version_number"],
            name="fk_runbook_proposals_base_version",
            ondelete="RESTRICT",
        ),
        Index(
            "idx_runbook_proposals_queue",
            "status",
            text("created_at DESC"),
        ),
        Index(
            "idx_runbook_proposals_source_incident",
            "source_incident_id",
            postgresql_where=text("source_incident_id IS NOT NULL"),
        ),
        Index(
            "idx_runbook_proposals_runbook",
            "runbook_id",
            postgresql_where=text("runbook_id IS NOT NULL"),
        ),
        Index(
            "idx_runbook_proposals_one_pending_review",
            "runbook_id",
            unique=True,
            postgresql_where=text("proposal_type = 'REVIEW' AND status = 'pending'"),
        ),
    )


class RunbookVersion(Base):
    __tablename__ = "runbook_versions"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    runbook_id = Column(
        Integer, ForeignKey("runbooks.id", ondelete="RESTRICT"), nullable=False
    )
    version_number = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)
    change_summary = Column(Text, nullable=False)
    created_by = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    approved_at = Column(TIMESTAMP(timezone=True), nullable=False)
    source_proposal_id = Column(
        BigInteger,
        ForeignKey("runbook_proposals.id", ondelete="RESTRICT"),
        nullable=True,
        unique=True,
    )
    restored_from_version_id = Column(
        BigInteger, ForeignKey("runbook_versions.id", ondelete="SET NULL"), nullable=True
    )
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint("version_number > 0", name="ck_runbook_versions_number"),
        UniqueConstraint(
            "runbook_id", "version_number", name="uq_runbook_versions_number"
        ),
        Index(
            "idx_runbook_versions_history",
            "runbook_id",
            text("version_number DESC"),
        ),
    )


class RunbookUsageEvent(Base):
    __tablename__ = "runbook_usage_events"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    runbook_id = Column(
        Integer, ForeignKey("runbooks.id", ondelete="CASCADE"), nullable=False
    )
    incident_id = Column(
        BigInteger, ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True
    )
    event_type = Column(String(16), nullable=False)
    actor_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    idempotency_key = Column(String(255), nullable=True, unique=True)
    used_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint(
            "event_type IN ('view', 'incident_link')",
            name="ck_runbook_usage_events_type",
        ),
        Index(
            "idx_runbook_usage_events_runbook_time",
            "runbook_id",
            "used_at",
        ),
        Index(
            "idx_runbook_usage_events_incident",
            "incident_id",
            postgresql_where=text("incident_id IS NOT NULL"),
        ),
    )
