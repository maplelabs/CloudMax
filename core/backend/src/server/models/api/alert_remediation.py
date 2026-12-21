"""
Pydantic models for Alert / Alert Group Remediation Steps API endpoints.
"""
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field

from .enums import RemediationApprovalStatus


class RemediationStepResponse(BaseModel):
    """A single remediation step for API responses."""

    title: str
    description: str
    action_type: str
    command: Optional[str] = None
    risk_level: str = "medium"
    expected_outcome: Optional[str] = None
    evidence: Optional[str] = None

    # Phase 2: human approval audit trail for this specific step, if any decision
    # has been recorded yet. None means no human has approved or rejected it.
    approval_status: Optional[RemediationApprovalStatus] = Field(
        default=None, description="approved | rejected, or null if not yet reviewed"
    )
    approved_by: Optional[str] = Field(default=None, description="Username of the reviewing user")
    reviewed_at: Optional[datetime] = Field(default=None, description="When the approve/reject decision was made")
    rejected_reason: Optional[str] = Field(default=None, description="Reason given when rejecting this step")


class RemediationStepsResponse(BaseModel):
    """Response model for the remediation steps endpoint."""

    status: str = Field(description="pending | in_progress | processing | completed | success | failed | error")
    summary: Optional[str] = Field(default=None, description="Short summary of the remediation approach")
    steps: List[RemediationStepResponse] = Field(default_factory=list)
    requires_human_approval: bool = Field(
        default=True, description="Always true - remediation steps require human approval before being applied."
    )
    message: Optional[str] = Field(
        default=None, description="Human-readable status message when no steps are available yet."
    )
    plan_version: Optional[datetime] = Field(
        default=None,
        description=(
            "When this specific plan was generated. Clients should echo this back on "
            "approve/reject calls so a decision made against a plan that has since been "
            "regenerated is rejected (409) instead of silently attaching to an unrelated "
            "new plan's step at the same index."
        ),
    )


class RemediationStepRejectRequest(BaseModel):
    """Request body for rejecting a remediation step."""

    reason: Optional[str] = Field(default=None, description="Optional reason for rejecting this step.")
    plan_version: Optional[datetime] = Field(
        default=None,
        description="The plan_version the client last fetched; mismatch against the current "
                     "stored plan returns 409 instead of silently misapplying the decision.",
    )


class RemediationStepApproveRequest(BaseModel):
    """Request body for approving a remediation step."""

    plan_version: Optional[datetime] = Field(
        default=None,
        description="The plan_version the client last fetched; mismatch against the current "
                     "stored plan returns 409 instead of silently misapplying the decision.",
    )


class RemediationStepApprovalResponse(BaseModel):
    """Response returned after recording an approve/reject decision on a step."""

    step_index: int
    status: RemediationApprovalStatus
    approved_by: str
    reviewed_at: datetime
    reason: Optional[str] = None


class RemediationRegenerateResponse(BaseModel):
    """Response returned after (re-)enqueuing remediation plan generation."""

    job_id: str = Field(description="RQ job ID of the enqueued remediation-generation job")
    status: str = Field(description="New remediation_status after enqueueing (always 'queued')")
    message: str = Field(description="Human-readable confirmation message")
