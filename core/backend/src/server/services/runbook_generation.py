"""Generate runbook proposals for explicit human review."""

import difflib
import json
import re
from datetime import datetime

from sqlalchemy import func, select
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

    prompt = f"""Create a concise, operational runbook in Markdown using only the incident data below.
Do not invent commands, configuration values, service names, or remediation actions. If a necessary
procedure is not evidenced, mark it as requiring engineer validation.
Use exactly these level-two headings, in this order:
## Overview
## Symptoms
## Diagnosis Steps
## Resolution Steps
## Verification

Incident title: {incident.title}
Service: {incident.service_name}
Root cause: {incident.root_cause_summary}
Evidence: {json.dumps(incident.evidence_collected or [], ensure_ascii=False)}
Resolution steps: {json.dumps(incident.resolution_steps or [], ensure_ascii=False)}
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
    """Queue an existing runbook for verification without changing its content."""
    from src.server.models.db import RunbookProposalDBModel, RunbookVersionDBModel

    existing = await session.scalar(
        select(RunbookProposalDBModel.id).where(
            RunbookProposalDBModel.runbook_id == runbook.id,
            RunbookProposalDBModel.proposal_type == "REVIEW",
            RunbookProposalDBModel.status == "pending",
        )
    )
    if existing is not None:
        return None

    base_version = await session.scalar(
        select(func.max(RunbookVersionDBModel.version_number)).where(
            RunbookVersionDBModel.runbook_id == runbook.id
        )
    )
    runbook.needs_review = True
    runbook.review_reason = reason
    proposal = RunbookProposalDBModel(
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
    session.add(proposal)
    await session.flush()
    return proposal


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
    """Append the next immutable snapshot for a runbook."""
    from src.server.models.db import RunbookVersionDBModel

    latest = await session.scalar(
        select(func.max(RunbookVersionDBModel.version_number)).where(
            RunbookVersionDBModel.runbook_id == runbook_id
        )
    )
    version = RunbookVersionDBModel(
        runbook_id=runbook_id,
        version_number=(latest or 0) + 1,
        content=content,
        change_summary=change_summary,
        created_by=created_by,
        approved_by=approved_by,
        approved_at=approved_at,
        source_proposal_id=source_proposal_id,
        restored_from_version_id=restored_from_version_id,
    )
    session.add(version)
    await session.flush()
    return version
