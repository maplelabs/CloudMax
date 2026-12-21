"""
Remedy Agent package.

Generates structured, human-approvable remediation suggestions based on
the root cause analysis and evidence gathered during triage. This agent
never executes any action - it only proposes steps for a human to review
and approve.
"""
from .agent import RemedyAgent
from .schema import RemediationPlan, RemediationStep, RemedyGenerationResult

__all__ = ["RemedyAgent", "RemediationPlan", "RemediationStep", "RemedyGenerationResult"]
