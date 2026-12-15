import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from src.server.apis_v1.dependencies import async_db_session
from src.server.models.db import IncidentOutboxEventDBModel
from src.server.services.runbook_generation import create_runbook_proposal_from_incident
from src.server.utilities import get_queue

logger = logging.getLogger(__name__)


async def process_incident_outbox_event_async(event_id: int) -> None:
    async with async_db_session() as session:
        event = await session.scalar(
            select(IncidentOutboxEventDBModel)
            .where(IncidentOutboxEventDBModel.id == event_id)
            .with_for_update()
        )
        if event is None:
            raise ValueError(f"Incident outbox event {event_id} was not found")
        if event.processed_at is not None:
            return

        try:
            await create_runbook_proposal_from_incident(session, event.incident_id)
            event.processed_at = datetime.now(timezone.utc)
            event.last_error = None
            await session.commit()
        except Exception as exc:
            await session.rollback()
            async with async_db_session() as error_session:
                failed_event = await error_session.scalar(
                    select(IncidentOutboxEventDBModel)
                    .where(IncidentOutboxEventDBModel.id == event_id)
                    .with_for_update()
                )
                if failed_event is None:
                    raise ValueError(
                        f"Incident outbox event {event_id} disappeared during processing"
                    ) from exc
                if failed_event.processed_at is None:
                    failed_event.attempt_count += 1
                    failed_event.last_error = str(exc)[:4000]
                    delay_seconds = min(3600, 30 * (2 ** min(failed_event.attempt_count, 7)))
                    failed_event.available_at = datetime.now(timezone.utc) + timedelta(
                        seconds=delay_seconds
                    )
                    await error_session.commit()
            logger.exception(
                "Failed to process incident outbox event %s", event_id
            )
            raise


def process_incident_outbox_event(event_id: int) -> None:
    asyncio.run(process_incident_outbox_event_async(event_id))


async def enqueue_pending_incident_outbox_events_async() -> int:
    now = datetime.now(timezone.utc)
    async with async_db_session() as session:
        events = await session.scalars(
            select(IncidentOutboxEventDBModel)
            .where(
                IncidentOutboxEventDBModel.processed_at.is_(None),
                IncidentOutboxEventDBModel.available_at <= now,
            )
            .order_by(IncidentOutboxEventDBModel.created_at)
            .limit(50)
        )
        event_ids = [event.id for event in events]

    queue = get_queue(os.getenv("RQ_TRIAGE_QUEUE_NAME", "group_triage"))
    for event_id in event_ids:
        queue.enqueue(
            process_incident_outbox_event,
            event_id,
            job_timeout=1800,
        )
    return len(event_ids)


def enqueue_pending_incident_outbox_events() -> int:
    count = asyncio.run(enqueue_pending_incident_outbox_events_async())
    logger.info("Enqueued %d pending incident outbox events", count)
    return count
