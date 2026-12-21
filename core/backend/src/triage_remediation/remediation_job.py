"""
Remediation job for individual alert triages.

Runs as a separate RQ job, enqueued only after the parent triage has
already committed status=SUCCESS, so remedy generation's own LLM call
never adds to the triage job's own runtime or delays "triage complete"
being visible to the user.
"""
import asyncio
import json
import logging
from datetime import datetime, timezone
from decimal import Decimal

from src.server.apis_v1.dependencies import async_db_session
from src.server.apis_v1.helpers import clear_remediation_step_approvals
from src.server.models.api.enums import RemediationSubjectType, Status
from src.server.models.db import AlertDBModel, TriageDBModel
from src.server.utilities import get_queue
from src.triage.agents.remedy_agent import RemedyAgent

logger = logging.getLogger(__name__)


async def run_remediation_analysis(triage_id: int) -> None:
    """
    Generate a remediation plan for a completed individual-alert triage.

    Args:
        triage_id: Primary key of the Triage record to generate remediation for.
    """
    async with async_db_session() as session:
        triage_record = await session.get(TriageDBModel, triage_id)
        if not triage_record:
            raise ValueError(f"Triage record {triage_id} not found")

        if not triage_record.root_cause_summary:
            logger.warning(
                f"triage_id={triage_id} -> No root cause summary available, skipping remediation"
            )
            triage_record.remediation_status = Status.ERROR
            await session.commit()
            return

        alert_data = await session.get(AlertDBModel, triage_record.alert_id)
        if not alert_data:
            raise ValueError(f"Alert {triage_record.alert_id} not found for triage {triage_id}")

        triage_record.remediation_status = Status.PROCESSING
        await session.commit()

        try:
            remedy_agent = RemedyAgent()
            alert_context = f"Alert:\n{json.dumps(alert_data.payload, indent=2, default=str)}"
            remedy_result = await remedy_agent.generate_remediation_plan(
                alert_context=alert_context,
                root_cause_summary=triage_record.root_cause_summary,
            )

            # Each retriage gets a brand new triage_id, so this is mostly defensive
            # hygiene (no stale approval could otherwise attach to this triage_id),
            # but keeps this job symmetric with the group remediation job.
            await clear_remediation_step_approvals(session, RemediationSubjectType.ALERT, triage_id)

            triage_record.remediation_steps = remedy_result.plan.model_dump()
            triage_record.remediation_status = Status.SUCCESS
            triage_record.remediation_generated_at = datetime.now(timezone.utc)

            # Track the Remedy Agent's own LLM cost in its own dedicated columns
            # (Phase 3) so RCA cost and remediation cost can be reported separately.
            # Regenerating remediation (via the /regenerate endpoint) reuses this same
            # triage_id, so the *previous* remediation cost contribution (if any) must
            # be backed out of the combined totals below before adding the new one --
            # otherwise every regeneration would double-count the prior attempt's cost.
            previous_remediation_tokens = triage_record.remediation_tokens_used or 0
            previous_remediation_price = triage_record.remediation_price_usd or Decimal(0)

            triage_record.remediation_tokens_used = remedy_result.tokens_used
            triage_record.remediation_price_usd = Decimal(str(remedy_result.price_usd))

            # Fold into the combined tokens_used/price_usd totals so existing Overview
            # stats queries (which sum TriageDBModel.tokens_used/price_usd) keep
            # reflecting the full triage+remediation cost without any changes there.
            triage_record.tokens_used = (
                (triage_record.tokens_used or 0) - previous_remediation_tokens + remedy_result.tokens_used
            )
            triage_record.price_usd = (
                (triage_record.price_usd or Decimal(0)) - previous_remediation_price
                + Decimal(str(remedy_result.price_usd))
            )
            await session.commit()

            logger.info(
                f"triage_id={triage_id} -> Generated {len(remedy_result.plan.steps)} remediation step(s), "
                f"remediation cost: ${remedy_result.price_usd:.4f} ({remedy_result.tokens_used} tokens)"
            )
        except Exception:
            logger.exception(f"triage_id={triage_id} -> Failed to generate remediation plan")
            triage_record.remediation_status = Status.ERROR
            await session.commit()


def execute_remediation_job(triage_id: int):
    """Synchronous RQ entrypoint for individual-alert remediation generation."""
    try:
        asyncio.run(run_remediation_analysis(triage_id))
    except Exception:
        logger.exception(f"triage_id={triage_id} -> Failed to execute remediation job")


def enqueue_remediation_job(triage_id: int) -> str:
    """
    Enqueue a remediation-generation job for a completed individual-alert triage.

    Args:
        triage_id: Primary key of the Triage record to generate remediation for.

    Returns:
        RQ job ID for tracking.
    """
    try:
        queue = get_queue("triages_to_remediate")

        job = queue.enqueue(
            execute_remediation_job,
            triage_id=triage_id,
            job_timeout="10m",
        )

        logger.info(f"triage_id={triage_id} -> Enqueued remediation job {job.id}")

        return job.id

    except Exception:
        logger.exception(f"triage_id={triage_id} -> Failed to enqueue remediation job")
        raise
