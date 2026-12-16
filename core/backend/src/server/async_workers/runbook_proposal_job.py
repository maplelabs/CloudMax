"""Compatibility no-ops for queued work from the retired automatic proposal flow."""

import asyncio
import logging

logger = logging.getLogger(__name__)


async def process_incident_outbox_event_async(event_id: int) -> None:
    logger.warning(
        "Ignoring legacy incident outbox event %s; runbook proposals now require "
        "an explicit triage request",
        event_id,
    )


def process_incident_outbox_event(event_id: int) -> None:
    asyncio.run(process_incident_outbox_event_async(event_id))


async def enqueue_pending_incident_outbox_events_async() -> int:
    logger.warning(
        "Legacy incident outbox processing is disabled; runbook proposals require "
        "an explicit triage request"
    )
    return 0


def enqueue_pending_incident_outbox_events() -> int:
    return asyncio.run(enqueue_pending_incident_outbox_events_async())
