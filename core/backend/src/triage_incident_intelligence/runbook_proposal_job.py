"""
Runbook auto-proposal job, shared by both the individual-alert and alert-group
incident-sync jobs.

Runs as its own separate RQ job, enqueued only after an incident's RCA has
already been synced successfully (incident_sync_job.py / group_incident_sync_job.py
committed Status.SUCCESS), so the runbook-drafting LLM call (and, when a runbook is
being updated, the embedding + similarity-search call) never adds to the incident-sync
job's own runtime. Mirrors the triage -> remediation_job.py / incident_sync_job.py split
for the same reason (see TECHNICAL_SPEC.md section 3 / IMPLEMENTATION_PLAN.md Phase 3).

A failure here (LLM formatting error, embedding provider down, DB error) never touches
the triage/group triage/incident-sync status -- those are all already SUCCESS and stay
SUCCESS. There's no separate status field for this job's own outcome: a skipped or
failed auto-proposal just means no RunbookProposal row was created, and the manual
"Request runbook" endpoint remains available as a fallback.
"""
import asyncio
import logging

from src.server.apis_v1.dependencies import async_db_session
from src.server.services.incident_intelligence import maybe_auto_propose_runbook
from src.server.utilities import get_queue

logger = logging.getLogger(__name__)


async def run_runbook_proposal_job(incident_id: int) -> None:
    """
    Attempt to auto-propose a runbook for an incident whose RCA just completed.

    Args:
        incident_id: Primary key of the Incident record to consider for auto-proposal.
    """
    async with async_db_session() as session:
        try:
            proposal = await maybe_auto_propose_runbook(session, incident_id)
            await session.commit()

            if proposal is not None:
                logger.info(f"incident_id={incident_id} -> Auto-proposed runbook {proposal.id}")
            else:
                logger.info(
                    f"incident_id={incident_id} -> Auto-proposal skipped "
                    "(not High confidence, no RCA yet, or a pending proposal already exists)"
                )
        except Exception:
            logger.exception(f"incident_id={incident_id} -> Failed to auto-propose runbook")
            await session.rollback()


def execute_runbook_proposal_job(incident_id: int):
    """Synchronous RQ entrypoint for runbook auto-proposal."""
    try:
        asyncio.run(run_runbook_proposal_job(incident_id))
    except Exception:
        logger.exception(f"incident_id={incident_id} -> Failed to execute runbook proposal job")


def enqueue_runbook_proposal_job(incident_id: int) -> str:
    """
    Enqueue a runbook auto-proposal job for an incident.

    Args:
        incident_id: Primary key of the Incident record to consider for auto-proposal.

    Returns:
        RQ job ID for tracking.
    """
    try:
        queue = get_queue("incidents_to_propose_runbooks")

        job = queue.enqueue(
            execute_runbook_proposal_job,
            incident_id=incident_id,
            job_timeout="10m",
        )

        logger.info(f"incident_id={incident_id} -> Enqueued runbook proposal job {job.id}")

        return job.id

    except Exception:
        logger.exception(f"incident_id={incident_id} -> Failed to enqueue runbook proposal job")
        raise
