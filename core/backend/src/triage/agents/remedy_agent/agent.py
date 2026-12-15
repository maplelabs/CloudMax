"""
Remedy Agent implementation.

Unlike the other triage agents, the Remedy Agent does not need to call any
observability/MCP tools itself - it works purely off the alert payload and the
root cause analysis (plus evidence) already gathered by the orchestrator's
specialist agents during triage. It uses structured LLM output to produce a
`RemediationPlan` that is always a suggestion requiring human approval.
"""
import logging

from src.server.utilities.llm_manager import get_primary_llm_async
from src.triage.agents.remedy_agent.prompts import REMEDY_SYSTEM_PROMPT
from src.triage.agents.remedy_agent.schema import RemediationPlan

logger = logging.getLogger(__name__)


class RemedyAgent:
    """
    Generates structured remediation suggestions from a root cause analysis.

    This agent never executes anything - it only proposes remediation steps
    that must be reviewed and approved by a human operator.
    """

    def get_agent_name(self) -> str:
        return "RemedyAgent"

    def get_prompt(self) -> str:
        return REMEDY_SYSTEM_PROMPT

    async def generate_remediation_plan(
        self, alert_context: str, root_cause_summary: str
    ) -> RemediationPlan:
        """
        Generate a structured remediation plan.

        Args:
            alert_context: A textual representation of the alert payload.
            root_cause_summary: The root cause analysis (and evidence) produced during triage.

        Returns:
            RemediationPlan: Structured, human-approval-required remediation suggestions.
        """
        llm = await get_primary_llm_async()
        structured_llm = llm.with_structured_output(RemediationPlan)

        user_prompt = (
            f"ALERT CONTEXT:\n{alert_context}\n\n"
            f"ROOT CAUSE ANALYSIS (with evidence gathered during triage):\n{root_cause_summary}\n\n"
            "Produce a structured remediation plan following the rules in your instructions."
        )

        messages = [
            {"role": "system", "content": self.get_prompt()},
            {"role": "user", "content": user_prompt},
        ]

        try:
            plan = await structured_llm.ainvoke(messages)
            if not isinstance(plan, RemediationPlan):
                # Some providers may return a dict-like object; coerce defensively.
                plan = RemediationPlan.model_validate(plan)
            # Always enforce human approval requirement regardless of model output.
            plan.requires_human_approval = True
            return plan
        except Exception:
            logger.exception("RemedyAgent: Failed to generate remediation plan")
            raise
