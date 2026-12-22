"""
Incident-sync job for individual alert triages.

Runs as a separate RQ job, enqueued only after the parent triage has already
committed status=SUCCESS, so incident intelligence's own embedding + LLM-judged
RCA structuring never adds to the triage job's own runtime or delays "triage
complete" being visible to the user. Mirrors triage_remediation/remediation_job.py's
split for the same reason.

A malformed RCA JSON or a downstream failure (embedding provider down, DB error)
here never touches triage_record.status -- it is already SUCCESS and stays
SUCCESS. Only incident_intelligence_status reflects this job's own outcome.
"""
import asyncio
import logging

from src.server.apis_v1.dependencies import async_db_session
from src.server.models.api.enums import Status
from src.server.models.db import AlertDBModel, TriageDBModel
from src.server.services.incident_intelligence import (
    ensure_incident_for_alert,
    parse_structured_rca,
    update_incident_rca,
)
from src.server.utilities import get_queue

logger = logging.getLogger(__name__)


async def run_incident_sync(triage_id: int) -> None:
    """
    Parse the structured RCA from a completed individual-alert triage and sync it
    onto the linked incident.

    Args:
        triage_id: Primary key of the Triage record to sync incident intelligence for.
    """
    async with async_db_session() as session:
        triage_record = await session.get(TriageDBModel, triage_id)
        if not triage_record:
            raise ValueError(f"Triage record {triage_id} not found")

        triage_record.incident_intelligence_status = Status.PROCESSING
        await session.commit()

        try:
            structured_rca = parse_structured_rca(triage_record.root_cause_summary or "")
        except ValueError:
            logger.exception(
                f"triage_id={triage_id} -> RCA output did not satisfy the required JSON schema, "
                "skipping incident sync (triage itself remains SUCCESS)"
            )
            triage_record.incident_intelligence_status = Status.ERROR
            await session.commit()
            return

        alert_data = await session.get(AlertDBModel, triage_record.alert_id)
        if not alert_data:
            logger.error(
                f"triage_id={triage_id} -> Alert {triage_record.alert_id} not found, skipping incident sync"
            )
            triage_record.incident_intelligence_status = Status.ERROR
            await session.commit()
            return

        try:
            incident, _similar_incidents, _similar_runbooks = await ensure_incident_for_alert(
                session, alert_data
            )
            await update_incident_rca(session, incident.id, structured_rca)
            triage_record.incident_intelligence_status = Status.SUCCESS
            await session.commit()

            logger.info(
                f"triage_id={triage_id} -> Synced incident {incident.id} "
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
                    f"triage_id={triage_id} -> Failed to enqueue runbook proposal job"
                )
        except Exception:
            logger.exception(f"triage_id={triage_id} -> Failed to sync incident intelligence")
            triage_record.incident_intelligence_status = Status.ERROR
            await session.commit()


def execute_incident_sync_job(triage_id: int):
    """Synchronous RQ entrypoint for individual-alert incident sync."""
    try:
        asyncio.run(run_incident_sync(triage_id))
    except Exception:
        logger.exception(f"triage_id={triage_id} -> Failed to execute incident sync job")


def enqueue_incident_sync_job(triage_id: int) -> str:
    """
    Enqueue an incident-sync job for a completed individual-alert triage.

    Args:
        triage_id: Primary key of the Triage record to sync incident intelligence for.

    Returns:
        RQ job ID for tracking.
    """
    try:
        queue = get_queue("triages_to_sync_incidents")

        job = queue.enqueue(
            execute_incident_sync_job,
            triage_id=triage_id,
            job_timeout="10m",
        )

        logger.info(f"triage_id={triage_id} -> Enqueued incident sync job {job.id}")

        return job.id

    except Exception:
        logger.exception(f"triage_id={triage_id} -> Failed to enqueue incident sync job")
        raise
