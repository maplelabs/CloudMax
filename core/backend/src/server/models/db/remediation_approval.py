"""
Database model for Remediation Step Approvals.

Provides the audit trail ("who approved/rejected what, and when") that the
Remediation Steps tab's own name promises but the initial version of the
feature did not implement. One row per (subject, step), upserted whenever a
human approves or rejects a suggested step. Rows are never created by the
Remedy Agent itself -- only by an explicit human action via the API.
"""
from sqlalchemy import Column, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from .base import Base, TimestampMixin
from ..api.enums import RemediationSubjectType, RemediationApprovalStatus


class RemediationStepApproval(Base, TimestampMixin):
    """
    Records a human approve/reject decision on a single remediation step.

    `subject_type` + `subject_id` together identify either a Triage (individual
    alert) or an AlertGroup, since a remediation plan can belong to either.
    `step_index` is the 0-based position of the step within the stored
    `RemediationPlan.steps` list at the time it was generated.
    """
    __tablename__ = "remediation_step_approvals"
    __table_args__ = (
        UniqueConstraint(
            "subject_type", "subject_id", "step_index",
            name="uq_remediation_step_approvals_subject_step",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)

    subject_type = Column(String(20), nullable=False, index=True)
    subject_id = Column(Integer, nullable=False, index=True)
    step_index = Column(Integer, nullable=False)

    status = Column(String(20), nullable=False)  # approved | rejected
    approved_by = Column(String(100), nullable=True, doc="Username of the approving/rejecting user")
    reason = Column(Text, nullable=True, doc="Reason given when rejecting a step")

    def __repr__(self):
        return (
            f"<RemediationStepApproval(subject_type='{self.subject_type}', "
            f"subject_id={self.subject_id}, step_index={self.step_index}, "
            f"status='{self.status}')>"
        )
