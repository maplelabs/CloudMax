"""
Incident-sync job for alert-group triages.

Runs as a separate RQ job, enqueued only after the parent group triage has
already committed triage_status=completed, so incident intelligence's own
embedding + LLM-judged RCA structuring never adds to the group triage job's
own runtime or delays "triage complete" being visible to the user.

A malformed RCA JSON or a downstream failure (embedding provider down, DB
error) here never touches group.triage_status -- it is already "completed"
and stays "completed". Only incident_intelligence_status reflects this job's
own outcome.
"""
import asyncio
import logging

from sqlalchemy import select

from src.server.apis_v1.dependencies import async_db_session
from src.server.models.api.enums import Status
from src.server.models.db import AlertDBModel, AlertGroupDBModel
from src.server.services.incident_intelligence import (
    ensure_incident_for_group,
    parse_structured_rca,
    update_incident_rca,
)
from src.server.utilities import get_queue

logger = logging.getLogger(__name__)


async def run_group_incident_sync(group_id: int) -> None:
    """
    Parse the structured RCA from a completed alert-group triage and sync it
    onto the linked incident.

    Args:
        group_id: Primary key of the AlertGroup record to sync incident intelligence for.
    """
    async with async_db_session() as session:
        group = await session.get(AlertGroupDBModel, group_id)
        if not group:
            raise ValueError(f"Alert group {group_id} not found")

        group.incident_intelligence_status = Status.PROCESSING.value
        await session.commit()

        try:
            structured_rca = parse_structured_rca(group.root_cause_summary or "")
        except ValueError:
            logger.exception(
                f"group_id={group_id} -> RCA output did not satisfy the required JSON schema, "
                "skipping incident sync (group triage itself remains completed)"
            )
            group.incident_intelligence_status = Status.ERROR.value
            await session.commit()
            return

        alerts = (
            await session.scalars(
                select(AlertDBModel)
                .where(AlertDBModel.group_id == group_id)
                .order_by(AlertDBModel.created_at.asc())
            )
        ).all()
        if not alerts:
            logger.error(f"group_id={group_id} -> No alerts found, skipping incident sync")
            group.incident_intelligence_status = Status.ERROR.value
            await session.commit()
            return

        try:
            incident, _similar_incidents, _similar_runbooks = await ensure_incident_for_group(
                session, group, list(alerts)
            )
            await update_incident_rca(session, incident.id, structured_rca)
            group.incident_intelligence_status = Status.SUCCESS.value
            await session.commit()

            logger.info(
                f"group_id={group_id} -> Synced incident {incident.id} "
                f"(confidence={structured_rca.confidence_level})"
            )

            # Runbook auto-proposal (High confidence only, see maybe_auto_propose_runbook)
            # runs as its own separate job so the drafting LLM call never adds to this
            # job's own runtime. Enqueued unconditionally; the job itself is a no-op for
            # anything other than High confidence. A failure to even enqueue it must not
            # affect the already-committed incident_intelligence_status=SUCCESS above.
            try:
                from src.triage_incident_intelligence import enqueue_runbook_proposal_job

                enqueue_runbook_proposal_job(incident_id=incident.id)
            except Exception:
                logger.exception(
                    f"group_id={group_id} -> Failed to enqueue runbook proposal job"
                )
        except Exception:
            logger.exception(f"group_id={group_id} -> Failed to sync incident intelligence")
            group.incident_intelligence_status = Status.ERROR.value
            await session.commit()


def execute_group_incident_sync_job(group_id: int):
    """Synchronous RQ entrypoint for alert-group incident sync."""
    try:
        asyncio.run(run_group_incident_sync(group_id))
    except Exception:
        logger.exception(f"group_id={group_id} -> Failed to execute group incident sync job")


def enqueue_group_incident_sync_job(group_id: int) -> str:
    """
    Enqueue an incident-sync job for a completed alert-group triage.

    Args:
        group_id: Primary key of the AlertGroup record to sync incident intelligence for.

    Returns:
        RQ job ID for tracking.
    """
    try:
        queue = get_queue("group_incident_sync")

        job = queue.enqueue(
            execute_group_incident_sync_job,
            group_id=group_id,
            job_timeout="10m",
        )

        logger.info(f"group_id={group_id} -> Enqueued group incident sync job {job.id}")

        return job.id

    except Exception:
        logger.exception(f"group_id={group_id} -> Failed to enqueue group incident sync job")
        raise
