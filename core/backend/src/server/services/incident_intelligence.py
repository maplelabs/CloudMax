import json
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
