import json
import logging
import re
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.models.db import (
    AlertDBModel,
    AlertGroupDBModel,
    IncidentAlertDBModel,
    IncidentDBModel,
    IncidentTimelineEventDBModel,
    RunbookDBModel,
    ServiceDeploymentDBModel,
    TrackedServiceDBModel,
    TriageDBModel,
)
from src.server.models.api.enums import Status
from src.server.utilities.embedding_manager import get_embedding_manager_async


RUNBOOK_SIMILARITY_THRESHOLD = 0.8

logger = logging.getLogger(__name__)


class StructuredRCA(BaseModel):
    root_cause_summary: str = Field(min_length=1)
    evidence_collected: list[str]
    confidence_level: Literal["High", "Medium", "Low"]
    confidence_reasoning: str = Field(min_length=1)
    resolution_steps: list[str] = Field(default_factory=list)


def parse_structured_rca(output: str) -> StructuredRCA:
    """Validate the orchestrator's JSON RCA contract."""
    candidate = output.strip()
    fenced = re.search(
        r"```(?:json)?\s*(.*?)\s*```",
        candidate,
        re.DOTALL | re.IGNORECASE,
    )
    if fenced:
        candidate = fenced.group(1).strip()
    else:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start >= 0 and end > start:
            candidate = candidate[start : end + 1]

    try:
        payload = json.loads(candidate)
        return StructuredRCA.model_validate(payload)
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ValueError("RCA output did not satisfy the required JSON schema") from exc


async def embed_text(value: str) -> list[float]:
    if not value.strip():
        raise ValueError("Embedding input cannot be empty")

    manager = await get_embedding_manager_async()
    embedding = await manager.get_embedding_model().aembed_query(value)
    if len(embedding) != 1536:
        raise ValueError(f"Expected 1536 embedding dimensions, received {len(embedding)}")
    return [float(component) for component in embedding]


def _service_name(group: AlertGroupDBModel, alerts: list[AlertDBModel]) -> str:
    for alert in alerts:
        payload = alert.payload or {}
        labels = payload.get("labels") or {}
        for key in ("service_name", "service", "app", "job"):
            value = labels.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:255]
    return (group.group_name or f"alert-group-{group.id}")[:255]


def _service_name_for_alert(alert: AlertDBModel) -> str:
    payload = alert.payload or {}
    labels = payload.get("labels") or {}
    for key in ("service_name", "service", "app", "job"):
        value = labels.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:255]
    return (alert.alert_name or f"alert-{alert.id}")[:255]


def _error_log_text(alerts: list[AlertDBModel]) -> str:
    fragments: list[str] = []
    for alert in alerts:
        payload = alert.payload or {}
        annotations = payload.get("annotations") or {}
        log_text = payload.get("logs") or annotations.get("logs") or annotations.get("description")
        if log_text:
            fragments.append(f"{alert.alert_name or 'Alert'}: {str(log_text)}")
    return "\n\n".join(fragments)[:100_000]


async def _similar_incidents(
    session: AsyncSession,
    embedding: list[float],
    *,
    exclude_incident_id: int | None = None,
    limit: int = 3,
) -> list[dict]:
    distance = IncidentDBModel.embedding.cosine_distance(embedding)
    successful_triage = (
        select(TriageDBModel.id)
        .join(
            IncidentAlertDBModel,
            IncidentAlertDBModel.alert_id == TriageDBModel.alert_id,
        )
        .where(
            IncidentAlertDBModel.incident_id == IncidentDBModel.id,
            TriageDBModel.status == Status.SUCCESS,
        )
        .exists()
    )
    stmt = (
        select(IncidentDBModel, distance.label("distance"))
        .where(
            successful_triage,
            IncidentDBModel.status == "resolved",
            func.length(func.trim(IncidentDBModel.root_cause_summary)) > 0,
            IncidentDBModel.confidence_level.in_(("High", "Medium", "Low")),
            func.length(func.trim(IncidentDBModel.confidence_reasoning)) > 0,
            IncidentDBModel.embedding.is_not(None),
        )
        .order_by(distance)
        .limit(limit + (1 if exclude_incident_id is not None else 0))
    )
    if exclude_incident_id is not None:
        stmt = stmt.where(IncidentDBModel.id != exclude_incident_id)

    rows = (await session.execute(stmt)).all()
    return [
        {
            "id": row.Incident.id,
            "title": row.Incident.title,
            "service_name": row.Incident.service_name,
            "root_cause_summary": row.Incident.root_cause_summary,
            "resolution_steps": row.Incident.resolution_steps,
            "similarity_score": max(0.0, min(1.0, 1.0 - float(row.distance))),
        }
        for row in rows[:limit]
    ]


async def _similar_runbooks(
    session: AsyncSession,
    embedding: list[float],
    *,
    limit: int = 3,
    minimum_similarity: float = RUNBOOK_SIMILARITY_THRESHOLD,
) -> list[dict]:
    distance = RunbookDBModel.embedding.cosine_distance(embedding)
    stmt = (
        select(RunbookDBModel, distance.label("distance"))
        .where(
            RunbookDBModel.is_active.is_(True),
            RunbookDBModel.needs_review.is_(False),
            RunbookDBModel.embedding.is_not(None),
        )
        .order_by(distance)
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    matches = [
        {
            "id": row.Runbook.id,
            "title": row.Runbook.title,
            "content": row.Runbook.content,
            "similarity_score": max(0.0, min(1.0, 1.0 - float(row.distance))),
        }
        for row in rows
    ]
    return [
        match for match in matches
        if match["similarity_score"] >= minimum_similarity
    ]


async def get_similarity_context_for_alert(session: AsyncSession, alert: AlertDBModel) -> str:
    """
    Best-effort, read-only similarity lookup for the orchestrator prompt.

    This does NOT create or update an `incidents` row -- that happens later,
    asynchronously, in the incident-sync job via ensure_incident_for_alert. This
    only computes a throwaway embedding to find similar resolved incidents /
    approved runbooks to cite as prompt context, kept off the incident-creation
    path so a failure here can never block incident creation and vice versa.

    Returns "" on any failure (embedding provider down, DB error, etc.) so a
    failure here never blocks or fails the triage itself.
    """
    try:
        service_name = _service_name_for_alert(alert)
        error_logs = _error_log_text([alert])
        title = (alert.alert_name or f"Alert {alert.id}")[:500]
        embedding = await embed_text(f"{title}\nService: {service_name}\n{error_logs}")
        similar_incidents = await _similar_incidents(session, embedding)
        similar_runbooks = await _similar_runbooks(session, embedding)
        return structured_rca_prompt_context(similar_incidents, similar_runbooks)
    except Exception:
        logger.exception(
            f"alert_id={alert.id} -> Failed to build incident-intelligence similarity context; "
            "continuing triage without it"
        )
        # The caller keeps using this same session afterward -- if the failure came
        # from a DB query (not just the embedding call), the transaction would
        # otherwise be left aborted, breaking every subsequent commit in the triage.
        await session.rollback()
        return ""


async def get_similarity_context_for_group(
    session: AsyncSession, group: AlertGroupDBModel, alerts: list[AlertDBModel]
) -> str:
    """
    Same as get_similarity_context_for_alert, for alert groups: a best-effort,
    read-only similarity lookup for the orchestrator prompt that does NOT create
    or update an `incidents` row. Returns "" on any failure.
    """
    try:
        service_name = _service_name(group, alerts)
        error_logs = _error_log_text(alerts)
        title = group.group_name[:500]
        embedding = await embed_text(f"{title}\nService: {service_name}\n{error_logs}")
        similar_incidents = await _similar_incidents(session, embedding)
        similar_runbooks = await _similar_runbooks(session, embedding)
        return structured_rca_prompt_context(similar_incidents, similar_runbooks)
    except Exception:
        logger.exception(
            f"group_id={group.id} -> Failed to build incident-intelligence similarity context; "
            "continuing triage without it"
        )
        # The caller keeps using this same session afterward -- if the failure came
        # from a DB query (not just the embedding call), the transaction would
        # otherwise be left aborted, breaking every subsequent commit in the group triage.
        await session.rollback()
        return ""


async def ensure_incident_for_alert(
    session: AsyncSession, alert: AlertDBModel
) -> tuple[IncidentDBModel, list[dict], list[dict]]:
    service_name = _service_name_for_alert(alert)
    error_logs = _error_log_text([alert])
    title = (alert.alert_name or f"Alert {alert.id}")[:500]
    embedding = await embed_text(f"{title}\nService: {service_name}\n{error_logs}")

    await session.execute(
        insert(TrackedServiceDBModel)
        .values(name=service_name)
        .on_conflict_do_nothing(index_elements=[TrackedServiceDBModel.name])
    )
    service = await session.scalar(
        select(TrackedServiceDBModel).where(TrackedServiceDBModel.name == service_name)
    )
    if service is None:
        raise RuntimeError(f"Unable to load tracked service {service_name!r}")

    incident_id = await session.scalar(
        select(IncidentAlertDBModel.incident_id).where(
            IncidentAlertDBModel.alert_id == alert.id
        )
    )
    incident = (
        await session.get(IncidentDBModel, incident_id)
        if incident_id is not None
        else None
    )
    if incident is None:
        incident = IncidentDBModel(
            service_id=service.id,
            service_name=service_name,
            title=title,
            status="investigating",
            error_logs=error_logs,
            embedding=embedding,
        )
        session.add(incident)
        await session.flush()
        session.add(
            IncidentAlertDBModel(incident_id=incident.id, alert_id=alert.id)
        )
        session.add(
            IncidentTimelineEventDBModel(
                incident_id=incident.id,
                event_type="triage_started",
                description=f"Automated investigation started for alert {alert.id}.",
            )
        )
    else:
        incident.service_id = service.id
        incident.service_name = service_name
        incident.title = title
        incident.error_logs = error_logs
        incident.embedding = embedding
        if incident.status != "resolved":
            incident.status = "investigating"

    await session.flush()
    similar_incidents = await _similar_incidents(
        session, embedding, exclude_incident_id=incident.id
    )
    similar_runbooks = await _similar_runbooks(session, embedding)
    return incident, similar_incidents, similar_runbooks


async def ensure_incident_for_group(
    session: AsyncSession,
    group: AlertGroupDBModel,
    alerts: list[AlertDBModel],
) -> tuple[IncidentDBModel, list[dict], list[dict]]:
    service_name = _service_name(group, alerts)
    error_logs = _error_log_text(alerts)
    title = group.group_name[:500]
    embedding = await embed_text(f"{title}\nService: {service_name}\n{error_logs}")

    await session.execute(
        insert(TrackedServiceDBModel)
        .values(name=service_name)
        .on_conflict_do_nothing(index_elements=[TrackedServiceDBModel.name])
    )
    service = await session.scalar(
        select(TrackedServiceDBModel).where(TrackedServiceDBModel.name == service_name)
    )
    if service is None:
        raise RuntimeError(f"Unable to load tracked service {service_name!r}")

    incident = await session.scalar(
        select(IncidentDBModel).where(
            IncidentDBModel.source_alert_group_id == group.id
        )
    )
    is_new = incident is None
    if is_new:
        incident = IncidentDBModel(
            source_alert_group_id=group.id,
            service_id=service.id,
            service_name=service_name,
            title=title,
            status="investigating",
            error_logs=error_logs,
            embedding=embedding,
        )
        session.add(incident)
        await session.flush()
        session.add(
            IncidentTimelineEventDBModel(
                incident_id=incident.id,
                event_type="triage_started",
                description="Automated investigation started for this alert group.",
            )
        )
    else:
        incident.service_id = service.id
        incident.service_name = service_name
        incident.title = title
        incident.error_logs = error_logs
        incident.embedding = embedding
        if incident.status != "resolved":
            incident.status = "investigating"

    for alert in alerts:
        linked = await session.get(
            IncidentAlertDBModel, (incident.id, alert.id)
        )
        if linked is None:
            session.add(
                IncidentAlertDBModel(incident_id=incident.id, alert_id=alert.id)
            )

    await session.flush()
    similar_incidents = await _similar_incidents(
        session, embedding, exclude_incident_id=incident.id
    )
    similar_runbooks = await _similar_runbooks(session, embedding)
    return incident, similar_incidents, similar_runbooks


async def get_similar_resources_for_incident(
    session: AsyncSession, incident: IncidentDBModel
) -> tuple[list[dict], list[dict]]:
    if incident.embedding is None:
        return [], []
    embedding = [float(component) for component in incident.embedding]
    return (
        await _similar_incidents(
            session, embedding, exclude_incident_id=incident.id
        ),
        await _similar_runbooks(session, embedding),
    )


def structured_rca_prompt_context(
    similar_incidents: list[dict], similar_runbooks: list[dict]
) -> str:
    """Format retrieved evidence for the RCA confidence assessment."""
    if not similar_incidents and not similar_runbooks:
        return "No similar incidents with successful triage and valid RCA, or approved runbooks, were retrieved."
    return json.dumps(
        {
            "similar_successful_incidents": similar_incidents,
            "approved_runbooks": [
                {
                    "id": item["id"],
                    "title": item["title"],
                    "content": item["content"][:4000],
                    "similarity_score": item["similarity_score"],
                }
                for item in similar_runbooks
            ],
        },
        indent=2,
        default=str,
    )


async def update_incident_rca(
    session: AsyncSession,
    incident_id: int,
    rca: StructuredRCA,
) -> IncidentDBModel:
    incident = await session.get(IncidentDBModel, incident_id)
    if incident is None:
        raise ValueError(f"Incident {incident_id} was not found")

    incident.root_cause_summary = rca.root_cause_summary
    incident.evidence_collected = rca.evidence_collected
    incident.confidence_level = rca.confidence_level
    incident.confidence_reasoning = rca.confidence_reasoning
    incident.resolution_steps = rca.resolution_steps
    incident.updated_at = datetime.now(timezone.utc)
    session.add(
        IncidentTimelineEventDBModel(
            incident_id=incident.id,
            event_type="rca_completed",
            description=rca.root_cause_summary,
            details={
                "evidence_collected": rca.evidence_collected,
                "confidence_level": rca.confidence_level,
                "confidence_reasoning": rca.confidence_reasoning,
                "resolution_steps": rca.resolution_steps,
            },
        )
    )
    return incident


async def _resolve_remediation_subject_for_incident(
    session: AsyncSession,
    incident,
):
    """
    Resolve the (subject_type, subject_id, subject_record) that owns the remediation
    plan for an incident, mirroring `_resolve_alert_remediation_subject` in
    apis_v1/alerts.py: group incidents are keyed off `AlertGroupDBModel`, alert incidents
    off the alert's latest `TriageDBModel` (an alert-sourced incident is only ever linked
    to exactly one alert via `IncidentAlertDBModel` -- see `ensure_incident_for_alert`).

    Returns (None, None, None) if there's no owning record at all (e.g. the linked
    triage/group was deleted, or -- for alert incidents -- the link row itself is
    somehow missing).
    """
    from src.server.models.api.enums import RemediationSubjectType
    from src.server.models.db import AlertGroupDBModel

    if incident.source_alert_group_id is not None:
        subject = await session.get(AlertGroupDBModel, incident.source_alert_group_id)
        if subject is None:
            return None, None, None
        return RemediationSubjectType.GROUP, subject.id, subject

    alert_id = await session.scalar(
        select(IncidentAlertDBModel.alert_id).where(
            IncidentAlertDBModel.incident_id == incident.id
        )
    )
    if alert_id is None:
        return None, None, None

    subject = await session.scalar(
        select(TriageDBModel)
        .where(TriageDBModel.alert_id == alert_id)
        .order_by(TriageDBModel.created_at.desc())
    )
    if subject is None:
        return None, None, None
    return RemediationSubjectType.ALERT, subject.id, subject


async def incident_id_for_remediation_subject(
    session: AsyncSession,
    subject_type,
    subject_id: int,
) -> int | None:
    """
    Inverse of `_resolve_remediation_subject_for_incident`: given the (subject_type,
    subject_id) a remediation-step approval was just recorded against, find the
    `incidents` row it corresponds to, if any (there may be none yet if the flag is
    off, or the incident-sync job for this triage/group hasn't run yet).
    """
    from src.server.models.api.enums import RemediationSubjectType
    from src.server.models.db import IncidentDBModel

    if subject_type == RemediationSubjectType.GROUP:
        return await session.scalar(
            select(IncidentDBModel.id).where(
                IncidentDBModel.source_alert_group_id == subject_id
            )
        )

    alert_id = await session.scalar(
        select(TriageDBModel.alert_id).where(TriageDBModel.id == subject_id)
    )
    if alert_id is None:
        return None
    return await session.scalar(
        select(IncidentAlertDBModel.incident_id).where(
            IncidentAlertDBModel.alert_id == alert_id
        )
    )


async def get_approved_remediation_steps(session: AsyncSession, incident) -> list[str]:
    """
    Resolve the current text of every remediation step a human has approved for this
    incident's underlying triage/group, in step-index order.

    Returns [] (never raises) when there's no remediation plan at all, no approvals
    yet, or the owning triage/group record can no longer be found -- all normal,
    expected states (e.g. `remediation_generation_enabled` is off, or no step has been
    approved yet), not errors.
    """
    from src.server.models.api.enums import RemediationApprovalStatus
    from src.server.models.db import RemediationStepApprovalDBModel

    subject_type, subject_id, subject = await _resolve_remediation_subject_for_incident(
        session, incident
    )
    if subject is None or not subject.remediation_steps:
        return []

    steps = (subject.remediation_steps or {}).get("steps", [])
    if not steps:
        return []

    approved_indices = (
        await session.scalars(
            select(RemediationStepApprovalDBModel.step_index)
            .where(
                RemediationStepApprovalDBModel.subject_type == subject_type.value,
                RemediationStepApprovalDBModel.subject_id == subject_id,
                RemediationStepApprovalDBModel.status == RemediationApprovalStatus.APPROVED.value,
            )
            .order_by(RemediationStepApprovalDBModel.step_index)
        )
    ).all()

    return [steps[index] for index in approved_indices if 0 <= index < len(steps)]


async def maybe_auto_propose_runbook(
    session: AsyncSession,
    incident_id: int,
):
    """
    Auto-trigger a runbook proposal for an incident whose RCA just reached High
    confidence, with no dependency on incident resolution (see TECHNICAL_SPEC.md section 3.0).

    Remediation-aware gating (spec section 9.3): reads the owning triage/group's
    `remediation_status` fresh on every call (never cached/passed in).
      - status in (None, ERROR) -> Mode A: confidence alone is sufficient (unchanged
        from Phase 3). ERROR is deliberately Mode A, not Mode B -- if the Remedy Agent
        itself failed, there's no plan to ever approve, so waiting for an approval that
        can never come would permanently block auto-proposal.
      - status in (QUEUED, PROCESSING, SUCCESS) -> Mode B: additionally requires at
        least one approved remediation step to exist.

    Best-effort and idempotent: returns None (never raises) when the incident isn't
    High confidence yet, has no RCA, isn't eligible under the mode above, or already
    has a pending proposal -- the same duplicate-prevention check the manual
    `POST .../runbook-proposals` endpoint uses (apis_v1/incidents.py), replicated here
    since this is now a call site that can race with it and with itself (called from
    both the incident-sync job and a remediation-approval endpoint, for the same
    incident).

    Does not commit -- the caller commits as part of its own existing transaction, so
    the proposal creation is atomic with whatever triggered this call.
    """
    from src.server.models.api.enums import Status
    from src.server.models.db import IncidentDBModel, RunbookProposalDBModel
    from src.server.services.runbook_generation import create_runbook_proposal_from_incident

    incident = await session.scalar(
        select(IncidentDBModel).where(IncidentDBModel.id == incident_id).with_for_update()
    )
    if incident is None:
        logger.warning(f"incident_id={incident_id} -> Not found, skipping auto-proposal")
        return None

    if incident.confidence_level != "High" or not incident.root_cause_summary:
        return None

    _subject_type, _subject_id, subject = await _resolve_remediation_subject_for_incident(
        session, incident
    )
    remediation_status = getattr(subject, "remediation_status", None)

    if remediation_status not in (None, Status.ERROR):
        approved_steps = await get_approved_remediation_steps(session, incident)
        if not approved_steps:
            return None

    pending = await session.scalar(
        select(RunbookProposalDBModel.id).where(
            RunbookProposalDBModel.source_incident_id == incident_id,
            RunbookProposalDBModel.status == "pending",
        )
    )
    if pending is not None:
        return None

    proposal = await create_runbook_proposal_from_incident(session, incident_id, created_by=None)
    logger.info(
        f"incident_id={incident_id} -> Auto-proposed runbook {proposal.id} "
        f"(confidence={incident.confidence_level}, remediation_status={remediation_status})"
    )
    return proposal


async def record_runbook_usage(
    session: AsyncSession,
    *,
    runbook_id: int,
    event_type: str,
    actor_user_id: int | None,
    incident_id: int | None = None,
    idempotency_key: str | None = None,
) -> None:
    from src.server.models.db import RunbookUsageEventDBModel

    now = datetime.now(timezone.utc)
    event_insert = insert(RunbookUsageEventDBModel).values(
        runbook_id=runbook_id,
        incident_id=incident_id,
        event_type=event_type,
        actor_user_id=actor_user_id,
        idempotency_key=idempotency_key,
    )
    if idempotency_key:
        event_insert = event_insert.on_conflict_do_nothing(
            index_elements=[RunbookUsageEventDBModel.idempotency_key]
        )
    inserted_id = await session.scalar(
        event_insert.returning(RunbookUsageEventDBModel.id)
    )
    if inserted_id is None:
        return
    await session.execute(
        update(RunbookDBModel)
        .where(RunbookDBModel.id == runbook_id)
        .values(
            usage_count=RunbookDBModel.usage_count + 1,
            last_used_at=now,
        )
    )
