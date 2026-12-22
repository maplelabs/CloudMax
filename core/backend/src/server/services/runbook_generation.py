"""Generate runbook proposals for explicit human review."""

import difflib
import json
import re
from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession


_REQUIRED_RUNBOOK_SECTIONS = (
    "Overview",
    "Symptoms",
    "Diagnosis Steps",
    "Resolution Steps",
    "Verification",
)


def _markdown_from_llm_response(response: object) -> str:
    content = getattr(response, "content", response)
    if isinstance(content, list):
        content = "\n".join(
            item.get("text", "")
            for item in content
            if isinstance(item, dict) and isinstance(item.get("text"), str)
        )
    if not isinstance(content, str):
        raise ValueError("Runbook generation returned a non-text response")

    markdown = content.strip()
    fenced = re.fullmatch(
        r"```(?:markdown|md)?\s*(.*?)\s*```",
        markdown,
        re.DOTALL | re.IGNORECASE,
    )
    if fenced:
        markdown = fenced.group(1).strip()
    headings = re.findall(r"(?m)^##\s+(.+?)\s*$", markdown)
    if headings != list(_REQUIRED_RUNBOOK_SECTIONS):
        raise ValueError(
            "Generated runbook must contain the required level-two sections in order: "
            + ", ".join(_REQUIRED_RUNBOOK_SECTIONS)
        )
    return markdown


async def create_runbook_proposal_from_incident(
    session: AsyncSession,
    incident_id: int,
    created_by: int | None = None,
):
    """Create a pending proposal after an explicit request from incident triage."""
    from src.server.models.db import (
        IncidentDBModel,
        IncidentTimelineEventDBModel,
        RunbookDBModel,
        RunbookProposalDBModel,
        RunbookVersionDBModel,
    )
    from src.server.services.incident_intelligence import (
        RUNBOOK_SIMILARITY_THRESHOLD,
        embed_text,
        get_approved_remediation_steps,
    )
    from src.server.utilities.llm_manager import get_llm_async

    incident = await session.get(IncidentDBModel, incident_id)
    if incident is None or not incident.root_cause_summary:
        raise ValueError(
            f"Incident {incident_id} must have a root-cause summary before requesting a runbook"
        )

    events = await session.scalars(
        select(IncidentTimelineEventDBModel)
        .where(IncidentTimelineEventDBModel.incident_id == incident.id)
        .order_by(
            IncidentTimelineEventDBModel.occurred_at,
            IncidentTimelineEventDBModel.id,
        )
    )
    timeline = [
        {
            "occurred_at": event.occurred_at.isoformat(),
            "event_type": event.event_type,
            "description": event.description,
            "details": event.details or {},
        }
        for event in events
    ]

    # Spec section 9.1: the AI's own unreviewed RCA guess (`resolution_steps`) and any
    # human-approved remediation steps are kept as two separately labeled sections --
    # never merged, and never silently dropped when one side is empty (the "None have
    # been approved yet" fallback covers the common case where this fires before any
    # step exists/has been approved, e.g. Mode A or a manually-requested runbook).
    approved_remediation_steps = await get_approved_remediation_steps(session, incident)
    ai_suggested_text = (
        "\n".join(f"- {step}" for step in (incident.resolution_steps or []))
        or "None suggested."
    )
    human_approved_text = (
        "\n".join(f"- {step}" for step in approved_remediation_steps)
        or "None have been approved yet."
    )

    prompt = f"""Create a concise, operational runbook in Markdown using only the incident data below.
Do not invent commands, configuration values, service names, or remediation actions. If a necessary
procedure is not evidenced, mark it as requiring engineer validation.
Use exactly these level-two headings, in this order:
## Overview
## Symptoms
## Diagnosis Steps
## Resolution Steps
## Verification

For the Resolution Steps section, clearly distinguish between the two sources below --
do not merge them into a single undifferentiated list, and include both labels even if
one side has no entries:
AI-suggested steps (unreviewed, from the automated investigation):
{ai_suggested_text}
Human-approved steps (reviewed and approved by an engineer):
{human_approved_text}

Incident title: {incident.title}
Service: {incident.service_name}
Root cause: {incident.root_cause_summary}
Evidence: {json.dumps(incident.evidence_collected or [], ensure_ascii=False)}
Incident timeline: {json.dumps(timeline, ensure_ascii=False, default=str)}
"""
    llm = await get_llm_async()
    markdown = _markdown_from_llm_response(await llm.ainvoke(prompt))
    problem_summary = (
        f"Service: {incident.service_name}\n"
        f"Incident: {incident.title}\n"
        f"Root cause: {incident.root_cause_summary}"
    )
    query_embedding = await embed_text(problem_summary)

    distance = RunbookDBModel.embedding.cosine_distance(query_embedding)
    match = (
        await session.execute(
            select(RunbookDBModel, distance.label("distance"))
            .where(
                RunbookDBModel.is_active.is_(True),
                RunbookDBModel.needs_review.is_(False),
                RunbookDBModel.embedding.is_not(None),
            )
            .order_by(distance)
            .limit(1)
        )
    ).first()

    target = None
    similarity = None
    if match is not None:
        candidate, distance_value = match
        similarity = max(0.0, min(1.0, 1.0 - float(distance_value)))
        if similarity >= RUNBOOK_SIMILARITY_THRESHOLD:
            target = candidate

    base_version_number = None
    previous_content = None
    content_diff = None
    if target is not None:
        base_version_number = await session.scalar(
            select(func.max(RunbookVersionDBModel.version_number)).where(
                RunbookVersionDBModel.runbook_id == target.id
            )
        )
        previous_content = target.content
        content_diff = "".join(
            difflib.unified_diff(
                target.content.splitlines(keepends=True),
                markdown.splitlines(keepends=True),
                fromfile=f"{target.title} (current)",
                tofile=f"{incident.title} (proposed)",
            )
        )

    proposal = RunbookProposalDBModel(
        proposal_type="UPDATE" if target is not None else "NEW",
        runbook_id=target.id if target is not None else None,
        source_incident_id=incident.id,
        proposed_title=(
            target.title if target is not None else f"{incident.title[:240]} Runbook"
        ),
        problem_summary=problem_summary,
        proposed_content=markdown,
        previous_content=previous_content,
        content_diff=content_diff,
        similarity_score=similarity,
        change_summary=f"Requested from incident {incident.id}",
        base_version_number=base_version_number,
        created_by=created_by,
    )
    session.add(proposal)
    await session.flush()
    return proposal


async def create_runbook_review_proposal(
    session: AsyncSession,
    runbook,
    reason: str,
):
    """Queue an existing runbook for verification without changing its content.

    Race-safe: relies on the `idx_runbook_proposals_one_pending_review` unique partial
    index (one pending REVIEW proposal per runbook) via `INSERT ... ON CONFLICT DO
    NOTHING RETURNING id`, instead of a check-then-insert that two concurrent callers
    (e.g. two overlapping daily review-scan runs) could both pass before either commits,
    which would otherwise surface a bare `IntegrityError` as an unhandled 500.
    """
    from src.server.models.db import RunbookProposalDBModel, RunbookVersionDBModel

    base_version = await session.scalar(
        select(func.max(RunbookVersionDBModel.version_number)).where(
            RunbookVersionDBModel.runbook_id == runbook.id
        )
    )
    proposal_insert = (
        insert(RunbookProposalDBModel)
        .values(
            proposal_type="REVIEW",
            runbook_id=runbook.id,
            proposed_title=runbook.title,
            problem_summary=runbook.title,
            proposed_content=runbook.content,
            previous_content=runbook.content,
            change_summary="Engineer verification required; runbook content is unchanged.",
            review_reason=reason,
            base_version_number=base_version,
        )
        .on_conflict_do_nothing(
            index_elements=[RunbookProposalDBModel.runbook_id],
            index_where=text("proposal_type = 'REVIEW' AND status = 'pending'"),
        )
    )
    inserted_id = await session.scalar(proposal_insert.returning(RunbookProposalDBModel.id))
    if inserted_id is None:
        return None

    runbook.needs_review = True
    runbook.review_reason = reason
    await session.flush()
    return await session.get(RunbookProposalDBModel, inserted_id)


async def append_runbook_version(
    session: AsyncSession,
    *,
    runbook_id: int,
    content: str,
    change_summary: str,
    created_by: int | None,
    approved_by: int,
    approved_at: datetime,
    source_proposal_id: int | None = None,
    restored_from_version_id: int | None = None,
):
    """Append the next immutable snapshot for a runbook.

    Race-safe: wraps the `max(version_number) + 1` insert in a SAVEPOINT and retries
    once on `IntegrityError` (re-reading the new max before retrying), to recover from
    two near-simultaneous approvals for the same runbook both computing the same next
    `version_number` and colliding on `uq_runbook_versions_number`. Uses a SAVEPOINT
    (`session.begin_nested()`) rather than a full `session.rollback()` so a collision
    here cannot discard other not-yet-committed work the caller already flushed on this
    same session (e.g. `approve_runbook_proposal` flushes the proposal's
    `status="approved"` update before calling this, then commits after it returns).
    """
    from src.server.models.db import RunbookVersionDBModel

    async def _next_version_number() -> int:
        latest = await session.scalar(
            select(func.max(RunbookVersionDBModel.version_number)).where(
                RunbookVersionDBModel.runbook_id == runbook_id
            )
        )
        return (latest or 0) + 1

    def _build_version(version_number: int) -> "RunbookVersionDBModel":
        return RunbookVersionDBModel(
            runbook_id=runbook_id,
            version_number=version_number,
            content=content,
            change_summary=change_summary,
            created_by=created_by,
            approved_by=approved_by,
            approved_at=approved_at,
            source_proposal_id=source_proposal_id,
            restored_from_version_id=restored_from_version_id,
        )

    try:
        async with session.begin_nested():
            version = _build_version(await _next_version_number())
            session.add(version)
            await session.flush()
        return version
    except IntegrityError:
        # `session.add()` happened inside the SAVEPOINT above, so
        # `async with session.begin_nested()` already rolled back to it (and expunged
        # `version`) on this exception -- the session is immediately usable again,
        # nothing further to undo here.
        pass

    # Exactly one retry: re-read the max (now reflecting the other writer's insert, since
    # it must have committed for our attempt above to have failed with a unique-constraint
    # violation rather than blocking indefinitely) and attempt once more. If this also
    # collides, let the IntegrityError surface -- that would mean a genuine third
    # concurrent writer, which is not the scenario this fix targets.
    async with session.begin_nested():
        version = _build_version(await _next_version_number())
        session.add(version)
        await session.flush()
    return version
