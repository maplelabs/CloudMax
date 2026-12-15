"""
Pydantic schema for structured remediation output produced by the Remedy Agent.
"""
from typing import List, Optional

from pydantic import BaseModel, Field


class RemediationStep(BaseModel):
    """A single, concrete remediation action suggested for human approval."""

    title: str = Field(..., description="Short, action-oriented title, e.g. 'Restart payment-service pod'")
    description: str = Field(
        ..., description="Detailed explanation of the step, why it helps, and how to perform it."
    )
    action_type: str = Field(
        ...,
        description=(
            "Category of the action, e.g. 'restart', 'scale', 'rollback', 'config_change', "
            "'investigate', 'failover', 'other'."
        ),
    )
    command: Optional[str] = Field(
        default=None,
        description="Exact command / kubectl / CLI snippet to perform this step, if applicable.",
    )
    risk_level: str = Field(
        default="medium", description="Risk of applying this step: 'low', 'medium', or 'high'."
    )
    expected_outcome: Optional[str] = Field(
        default=None, description="What should be observed if the step resolves the issue."
    )
    evidence: Optional[str] = Field(
        default=None,
        description="Evidence from the triage investigation (logs/metrics/traces) that supports this step.",
    )


class RemediationPlan(BaseModel):
    """Structured remediation plan, requiring human approval before execution."""

    summary: str = Field(..., description="One or two sentence summary of the recommended remediation approach.")
    steps: List[RemediationStep] = Field(
        default_factory=list, description="Ordered list of suggested remediation steps."
    )
    requires_human_approval: bool = Field(
        default=True,
        description="Always true - remediation steps are suggestions only and must be approved by a human.",
    )
