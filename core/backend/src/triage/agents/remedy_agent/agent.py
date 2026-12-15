"""
Remedy Agent implementation.

Unlike the other triage agents, the Remedy Agent does not need to call any
observability/MCP tools itself - it works purely off the alert payload and the
root cause analysis (plus evidence) already gathered by the orchestrator's
specialist agents during triage. It uses structured LLM output to produce a
`RemediationPlan` that is always a suggestion requiring human approval.
"""
import logging

from src.server.utilities.llm_manager import get_primary_llm_async, get_primary_llm_price
from src.triage.agents.remedy_agent.prompts import REMEDY_SYSTEM_PROMPT
from src.triage.agents.remedy_agent.schema import RemediationPlan, RemedyGenerationResult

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
    ) -> RemedyGenerationResult:
        """
        Generate a structured remediation plan.

        Args:
            alert_context: A textual representation of the alert payload.
            root_cause_summary: The root cause analysis (and evidence) produced during triage.

        Returns:
            RemedyGenerationResult: The structured, human-approval-required remediation plan,
            plus the token usage / USD cost incurred generating it (0 if the provider did not
            report usage metadata), so callers can fold this into existing triage cost totals.
        """
        llm = await get_primary_llm_async()
        # include_raw=True surfaces the underlying AIMessage (with .usage_metadata) alongside
        # the parsed Pydantic object, so this one-shot call's cost isn't invisible to the
        # existing tokens_used / price_usd cost tracking used by the rest of the triage pipeline.
        structured_llm = llm.with_structured_output(RemediationPlan, include_raw=True)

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
            result = await structured_llm.ainvoke(messages)

            plan = result["parsed"] if isinstance(result, dict) else result
            if not isinstance(plan, RemediationPlan):
                # Some providers may return a dict-like object; coerce defensively.
                plan = RemediationPlan.model_validate(plan)
            # Always enforce human approval requirement regardless of model output.
            plan.requires_human_approval = True

            tokens_used = 0
            price_usd = 0.0
            raw_message = result.get("raw") if isinstance(result, dict) else None
            usage_metadata = getattr(raw_message, "usage_metadata", None)
            if usage_metadata:
                input_tokens = usage_metadata.get("input_tokens", 0) or 0
                output_tokens = usage_metadata.get("output_tokens", 0) or 0
                tokens_used = usage_metadata.get("total_tokens", input_tokens + output_tokens) or 0

                llm_price = await get_primary_llm_price()
                input_price = llm_price.get("input", 0)
                output_price = llm_price.get("output", 0)
                price_usd = (input_tokens / 1_000) * input_price + (output_tokens / 1_000) * output_price
            else:
                logger.warning("RemedyAgent: No usage_metadata on response; cost will be recorded as 0")

            return RemedyGenerationResult(plan=plan, tokens_used=tokens_used, price_usd=price_usd)
        except Exception:
            logger.exception("RemedyAgent: Failed to generate remediation plan")
            raise
