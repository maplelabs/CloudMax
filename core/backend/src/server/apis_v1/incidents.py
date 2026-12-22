from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.apis_v1.dependencies import get_current_user, get_db_session
from src.server.models.api.incident_intelligence import (
    IncidentCreateRequest,
    IncidentRCAResponse,
    IncidentResolveRequest,
    IncidentResponse,
    IncidentTimelineEventResponse,
    RunbookProposalResponse,
    ServiceDeploymentCreateRequest,
    SimilarIncidentResponse,
    SimilarRunbookResponse,
)
from src.server.models.db import (
    IncidentDBModel,
    IncidentAlertDBModel,
    IncidentTimelineEventDBModel,
    RunbookProposalDBModel,
    RunbookDBModel,
    ServiceDeploymentDBModel,
    TrackedServiceDBModel,
    UserDBModel,
)
from src.server.services.incident_intelligence import (
    embed_text,
    ensure_incident_for_group,
    get_similar_resources_for_incident,
    record_runbook_usage,
)
from src.server.services.runbook_generation import create_runbook_proposal_from_incident

router = APIRouter()


async def _response_for_incident(
    session: AsyncSession,
    incident: IncidentDBModel,
    *,
    similar_incidents: list[dict] | None = None,
    similar_runbooks: list[dict] | None = None,
) -> IncidentResponse:
    if similar_incidents is None or similar_runbooks is None:
        similar_incidents, similar_runbooks = await get_similar_resources_for_incident(
            session, incident
        )
    events = await session.scalars(
        select(IncidentTimelineEventDBModel)
        .where(IncidentTimelineEventDBModel.incident_id == incident.id)
        .order_by(
            IncidentTimelineEventDBModel.occurred_at,
            IncidentTimelineEventDBModel.id,
        )
    )
    return IncidentResponse(
        id=incident.id,
        source_alert_group_id=incident.source_alert_group_id,
        service_name=incident.service_name,
        title=incident.title,
        status=incident.status,
        error_logs=incident.error_logs,
        rca=IncidentRCAResponse(
            root_cause_summary=incident.root_cause_summary,
            evidence_collected=incident.evidence_collected or [],
            confidence_level=incident.confidence_level,
            confidence_reasoning=incident.confidence_reasoning,
            resolution_steps=incident.resolution_steps or [],
        ),
        rca_verified=incident.rca_verified,
        created_at=incident.created_at,
        updated_at=incident.updated_at,
        resolved_at=incident.resolved_at,
        similar_incidents=[
            SimilarIncidentResponse(**item) for item in similar_incidents
        ],
        similar_runbooks=[
            SimilarRunbookResponse(**item) for item in similar_runbooks
        ],
        timeline=[
            IncidentTimelineEventResponse(
                id=event.id,
                event_type=event.event_type,
                description=event.description,
                details=event.details or {},
                occurred_at=event.occurred_at,
            )
            for event in events
        ],
    )


@router.post("", response_model=IncidentResponse, status_code=status.HTTP_201_CREATED)
async def create_incident(
    request: IncidentCreateRequest,
    current_user: UserDBModel = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> IncidentResponse:
    service_name = request.service_name.strip()
    title = request.title.strip()
    if not service_name or not title:
        raise HTTPException(status_code=422, detail="Service name and title are required")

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

    embedding = await embed_text(
        f"{title}\nService: {service_name}\n{request.error_logs}"
    )
    incident = IncidentDBModel(
        service_id=service.id,
        service_name=service_name,
        title=title,
        status="open",
        error_logs=request.error_logs,
        embedding=embedding,
    )
    session.add(incident)
    await session.flush()
    session.add(
        IncidentTimelineEventDBModel(
            incident_id=incident.id,
            event_type="incident_created",
            description="Incident created.",
            actor_user_id=current_user.id,
        )
    )
    similar_incidents, similar_runbooks = await get_similar_resources_for_incident(
        session, incident
    )
    await session.commit()
    await session.refresh(incident)
    return await _response_for_incident(
        session,
        incident,
        similar_incidents=similar_incidents,
        similar_runbooks=similar_runbooks,
    )


@router.get(
    "/by-alert-group/{group_id}",
    response_model=IncidentResponse,
)
async def get_incident_for_alert_group(
    group_id: int,
    current_user: UserDBModel = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> IncidentResponse:
    incident = await session.scalar(
        select(IncidentDBModel).where(
            IncidentDBModel.source_alert_group_id == group_id
        )
    )
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found for alert group")
    return await _response_for_incident(session, incident)


@router.get(
    "/by-alert/{alert_id}",
    response_model=IncidentResponse,
)
async def get_incident_for_alert(
    alert_id: int,
    current_user: UserDBModel = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> IncidentResponse:
    incident = await session.scalar(
        select(IncidentDBModel)
        .join(
            IncidentAlertDBModel,
            IncidentAlertDBModel.incident_id == IncidentDBModel.id,
        )
        .where(IncidentAlertDBModel.alert_id == alert_id)
        .order_by(IncidentDBModel.created_at.desc())
        .limit(1)
    )
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found for alert")
    return await _response_for_incident(session, incident)


@router.get("/{incident_id}", response_model=IncidentResponse)
async def get_incident(
    incident_id: int,
    current_user: UserDBModel = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> IncidentResponse:
    incident = await session.get(IncidentDBModel, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return await _response_for_incident(session, incident)


@router.post("/{incident_id}/resolve", response_model=IncidentResponse)
async def resolve_incident(
    incident_id: int,
    request: IncidentResolveRequest,
    current_user: UserDBModel = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> IncidentResponse:
    if not request.verified:
        raise HTTPException(
            status_code=422,
            detail="Explicit RCA verification is required to resolve an incident",
        )

    incident = await session.scalar(
        select(IncidentDBModel)
        .where(IncidentDBModel.id == incident_id)
        .with_for_update()
    )
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    if incident.status == "resolved":
        raise HTTPException(status_code=409, detail="Incident is already resolved")
    if not incident.root_cause_summary or incident.confidence_level is None:
        raise HTTPException(
            status_code=409,
            detail="A structured RCA must be available before resolving the incident",
        )

    now = datetime.now(timezone.utc)
    incident.status = "resolved"
    incident.rca_verified = True
    incident.rca_verified_by = current_user.id
    incident.rca_verified_at = now
    incident.resolved_at = now
    incident.updated_at = now
    session.add(
        IncidentTimelineEventDBModel(
            incident_id=incident.id,
            event_type="incident_resolved",
            description="Incident resolved after engineer verification of the RCA.",
            actor_user_id=current_user.id,
            details={"confidence_level": incident.confidence_level},
            occurred_at=now,
        )
    )
    await session.commit()
    await session.refresh(incident)
    return await _response_for_incident(session, incident)


@router.post(
    "/{incident_id}/runbook-proposals",
    response_model=RunbookProposalResponse,
    status_code=status.HTTP_201_CREATED,
)
async def request_runbook_proposal(
    incident_id: int,
    current_user: UserDBModel = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> RunbookProposalResponse:
    incident = await session.scalar(
        select(IncidentDBModel)
        .where(IncidentDBModel.id == incident_id)
        .with_for_update()
    )
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    if not incident.root_cause_summary:
        raise HTTPException(
            status_code=409,
            detail="A root-cause analysis is required before requesting a runbook",
        )

    pending = await session.scalar(
        select(RunbookProposalDBModel.id).where(
            RunbookProposalDBModel.source_incident_id == incident_id,
            RunbookProposalDBModel.status == "pending",
        )
    )
    if pending is not None:
        raise HTTPException(
            status_code=409,
            detail="A pending runbook proposal already exists for this incident",
        )

    proposal = await create_runbook_proposal_from_incident(
        session,
        incident_id,
        created_by=(
            current_user.id if isinstance(current_user.id, int) else None
        ),
    )
    await session.commit()
    await session.refresh(proposal)
    return RunbookProposalResponse(
        id=proposal.id,
        proposal_type=proposal.proposal_type,
        status=proposal.status,
        runbook_id=proposal.runbook_id,
        source_incident_id=proposal.source_incident_id,
        incident_title=incident.title,
        proposed_title=proposal.proposed_title,
        problem_summary=proposal.problem_summary,
        proposed_content=proposal.proposed_content,
        previous_content=proposal.previous_content,
        content_diff=proposal.content_diff,
        similarity_score=(
            float(proposal.similarity_score)
            if proposal.similarity_score is not None
            else None
        ),
        change_summary=proposal.change_summary,
        review_reason=proposal.review_reason,
        base_version_number=proposal.base_version_number,
        created_at=proposal.created_at,
    )


@router.post("/{incident_id}/runbooks/{runbook_id}", status_code=status.HTTP_201_CREATED)
async def link_runbook_to_incident(
    incident_id: int,
    runbook_id: int,
    current_user: UserDBModel = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    incident = await session.get(IncidentDBModel, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    runbook = await session.get(RunbookDBModel, runbook_id)
    if runbook is None or not runbook.is_active:
        raise HTTPException(status_code=404, detail="Approved runbook not found")

    idempotency_key = f"incident-link:{incident_id}:{runbook_id}"
    await record_runbook_usage(
        session,
        runbook_id=runbook_id,
        incident_id=incident_id,
        event_type="incident_link",
        actor_user_id=(
            current_user.id if isinstance(current_user.id, int) else None
        ),
        idempotency_key=idempotency_key,
    )
    await session.commit()
    return {"status": "linked"}


@router.post(
    "/services/{service_id}/deployments",
    status_code=status.HTTP_201_CREATED,
)
async def record_service_deployment(
    service_id: int,
    request: ServiceDeploymentCreateRequest,
    current_user: UserDBModel = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    service = await session.get(TrackedServiceDBModel, service_id)
    if service is None:
        raise HTTPException(status_code=404, detail="Tracked service not found")

    deployed_at = request.deployed_at or datetime.now(timezone.utc)
    if deployed_at.tzinfo is None:
        deployed_at = deployed_at.replace(tzinfo=timezone.utc)
    result = await session.execute(
        insert(ServiceDeploymentDBModel)
        .values(
            service_id=service_id,
            deployment_id=request.deployment_id,
            service_version=request.service_version,
            deployed_at=deployed_at,
        )
        .on_conflict_do_nothing(
            index_elements=[
                ServiceDeploymentDBModel.service_id,
                ServiceDeploymentDBModel.deployment_id,
            ]
        )
        .returning(ServiceDeploymentDBModel.id)
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=409, detail="Deployment ID is already recorded")
    await session.commit()
    return {"status": "recorded"}
