"""
Database model for Alert Triage details.

This module defines the database table structure for storing alert triage
analysis information, including job tracking, analysis results, and metadata.
"""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, Numeric, Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from .base import Base, TimestampMixin
from ..api.enums import Status


class Triage(TimestampMixin, Base):
    """
    Database model for storing alert triage analysis details.

    This table tracks the lifecycle of alert triage analysis,
    including job metadata, analysis results, and performance metrics.
    """
    __tablename__ = "triages"

    id = Column(Integer, primary_key=True, autoincrement=True)

    # Foreign key relationship to alerts table
    alert_id = Column(Integer, ForeignKey("alerts.id", ondelete="CASCADE"), nullable=False, index=True)

    # Triage status and lifecycle
    status = Column(SAEnum(Status, name="status_enum"), nullable=True, index=True)

    # LangGraph thread ID and RQ job ID
    thread_id = Column(String(255), nullable=True, index=True)
    job_id = Column(String(255), nullable=True, index=True)

    # Error message (if any)
    error_message = Column(Text, nullable=True)

    # Analysis results
    root_cause_summary = Column(Text, nullable=True)

    # Remediation steps (structured JSON produced by the Remedy Agent after triage)
    remediation_steps = Column(JSONB, nullable=True, doc="Structured RemediationPlan JSON")
    remediation_status = Column(SAEnum(Status, name="status_enum"), nullable=True, index=True)

    # Result status of the async incident-sync job (parse_structured_rca +
    # ensure_incident_for_alert + update_incident_rca). NULL when incident
    # intelligence is disabled or the triage hasn't reached that stage yet.
    incident_intelligence_status = Column(SAEnum(Status, name="status_enum"), nullable=True, index=True)

    # Performance metrics
    tokens_used = Column(Integer, nullable=True)
    price_usd = Column(Numeric(10, 4), nullable=True)
    processing_time_sec = Column(Integer, nullable=True)

    # Remedy Agent's own LLM cost, broken out separately from the RCA cost above
    # (tokens_used/price_usd keep accumulating the combined total for backward
    # compatibility with existing stats queries).
    remediation_tokens_used = Column(Integer, nullable=True)
    remediation_price_usd = Column(Numeric(10, 4), nullable=True)
    # Stamped every time a remediation plan is (re)generated; exposed to clients as
    # `plan_version` so approve/reject can detect and reject a decision made against
    # a plan that has since been regenerated out from under the client.
    remediation_generated_at = Column(DateTime(timezone=True), nullable=True)
    llm_metrics = Column(JSONB, nullable=True, doc="LLM metrics tracker output including latency and call counts")

    # Relationships
    alert = relationship("Alert", back_populates="triage_sessions")

    def __repr__(self):
        return (
            f"<Triage(id={self.id}, alert_id={self.alert_id}, status='{self.status}', "
            f"thread_id='{self.thread_id}', job_id='{self.job_id}')>"
        )
