"""
Remediation job for alert-group triages.

Runs as a separate RQ job, enqueued only after the parent group triage has
already committed triage_status=completed, so remedy generation's own LLM
call never adds to the group triage job's own runtime or delays "triage
complete" being visible to the user.
"""
import asyncio
import json
import logging
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select

from src.server.apis_v1.dependencies import async_db_session
from src.server.apis_v1.helpers import clear_remediation_step_approvals
from src.server.models.api.enums import RemediationSubjectType, Status
from src.server.models.db import AlertDBModel, AlertGroupDBModel
from src.server.utilities import get_queue
from src.triage.agents.remedy_agent import RemedyAgent

logger = logging.getLogger(__name__)


async def run_group_remediation_analysis(group_id: int) -> None:
    """
    Generate a remediation plan for a completed alert-group triage.

    Args:
        group_id: Primary key of the AlertGroup record to generate remediation for.
    """
    async with async_db_session() as session:
        group = await session.get(AlertGroupDBModel, group_id)
        if not group:
            raise ValueError(f"Alert group {group_id} not found")

        if not group.root_cause_summary:
            logger.warning(
                f"group_id={group_id} -> No root cause summary available, skipping remediation"
            )
            group.remediation_status = Status.ERROR.value
            await session.commit()
            return

        group.remediation_status = Status.PROCESSING.value
        await session.commit()

        try:
            alerts = (
                await session.scalars(
                    select(AlertDBModel)
                    .where(AlertDBModel.group_id == group_id)
                    .order_by(AlertDBModel.created_at.asc())
                )
            ).all()

            alerts_context = []
            for i, alert in enumerate(alerts, 1):
                payload = alert.payload or {}
                alerts_context.append(
                    {
                        "sequence": i,
                        "alert_id": alert.id,
                        "alert_name": alert.alert_name,
                        "severity": alert.severity.value if alert.severity else "unknown",
                        "timestamp": alert.created_at.isoformat(),
                        "source": alert.alert_source,
                        "labels": payload.get("labels", {}),
                        "payload": payload,
                    }
                )

            remedy_agent = RemedyAgent()
            alert_context = (
                f"Alert Group: {group.group_name}\n"
                f"Total Alerts: {len(alerts)}\n"
                f"Alerts: {json.dumps(alerts_context, indent=2, default=str)}"
            )
            remedy_result = await remedy_agent.generate_remediation_plan(
                alert_context=alert_context,
                root_cause_summary=group.root_cause_summary,
            )

            # Regenerating a plan for the same group_id must not let the *previous*
            # plan's approve/reject decisions silently carry over onto the new
            # plan's steps (group_id, unlike an individual alert's triage_id, stays
            # the same across remediation regenerations).
            await clear_remediation_step_approvals(session, RemediationSubjectType.GROUP, group.id)

            group.remediation_steps = remedy_result.plan.model_dump()
            group.remediation_status = Status.SUCCESS.value
            group.remediation_generated_at = datetime.now(timezone.utc)

            # Track the Remedy Agent's own LLM cost in its own dedicated columns
            # (Phase 3) so RCA cost and remediation cost can be reported separately.
            # Regenerating remediation (via the /regenerate endpoint, or a group
            # retriage) reuses this same group_id, so the *previous* remediation
            # cost contribution (if any) must be backed out of the combined totals
            # below before adding the new one -- otherwise every regeneration would
            # double-count the prior attempt's cost.
            previous_remediation_tokens = group.remediation_tokens_used or 0
            previous_remediation_price = group.remediation_price_usd or Decimal(0)

            group.remediation_tokens_used = remedy_result.tokens_used
            group.remediation_price_usd = Decimal(str(remedy_result.price_usd))

            # Fold into the combined tokens_used/price_usd totals so existing Overview
            # stats queries (which sum AlertGroupDBModel.tokens_used/price_usd) keep
            # reflecting the full triage+remediation cost without any changes there.
            group.tokens_used = (
                (group.tokens_used or 0) - previous_remediation_tokens + remedy_result.tokens_used
            )
            group.price_usd = (
                (group.price_usd or Decimal(0)) - previous_remediation_price
                + Decimal(str(remedy_result.price_usd))
            )
            await session.commit()

            logger.info(
                f"group_id={group_id} -> Generated {len(remedy_result.plan.steps)} remediation step(s), "
                f"remediation cost: ${remedy_result.price_usd:.4f} ({remedy_result.tokens_used} tokens)"
            )
        except Exception:
            logger.exception(f"group_id={group_id} -> Failed to generate remediation plan")
            group.remediation_status = Status.ERROR.value
            await session.commit()


def execute_group_remediation_job(group_id: int):
    """Synchronous RQ entrypoint for alert-group remediation generation."""
    try:
        asyncio.run(run_group_remediation_analysis(group_id))
    except Exception:
        logger.exception(f"group_id={group_id} -> Failed to execute group remediation job")


def enqueue_group_remediation_job(group_id: int) -> str:
    """
    Enqueue a remediation-generation job for a completed alert-group triage.

    Args:
        group_id: Primary key of the AlertGroup record to generate remediation for.

    Returns:
        RQ job ID for tracking.
    """
    try:
        queue = get_queue("group_remediations")

        job = queue.enqueue(
            execute_group_remediation_job,
            group_id=group_id,
            job_timeout="10m",
        )

        logger.info(f"group_id={group_id} -> Enqueued group remediation job {job.id}")

        return job.id

    except Exception:
        logger.exception(f"group_id={group_id} -> Failed to enqueue group remediation job")
        raise
