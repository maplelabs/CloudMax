"""
Pydantic models for Alert / Alert Group Remediation Steps API endpoints.
"""
from typing import List, Optional

from pydantic import BaseModel, Field


class RemediationStepResponse(BaseModel):
    """A single remediation step for API responses."""

    title: str
    description: str
    action_type: str
    command: Optional[str] = None
    risk_level: str = "medium"
    expected_outcome: Optional[str] = None
    evidence: Optional[str] = None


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
