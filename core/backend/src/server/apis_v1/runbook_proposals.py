from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.apis_v1.dependencies import get_current_user, get_db_session
from src.server.models.api.incident_intelligence import (
    RunbookProposalDecisionRequest,
    RunbookProposalResponse,
    RunbookRestoreRequest,
    RunbookVersionResponse,
)
from src.server.models.db import (
    IncidentDBModel,
    RunbookDBModel,
    RunbookProposalDBModel,
    RunbookVersionDBModel,
    TrackedServiceDBModel,
    UserDBModel,
)
from src.server.services.incident_intelligence import embed_text
from src.server.services.runbook_generation import append_runbook_version

router = APIRouter()


async def _proposal_response(
    session: AsyncSession, proposal: RunbookProposalDBModel
) -> RunbookProposalResponse:
    incident_title = None
    if proposal.source_incident_id is not None:
        incident_title = await session.scalar(
            select(IncidentDBModel.title).where(
                IncidentDBModel.id == proposal.source_incident_id
            )
        )
    return RunbookProposalResponse(
        id=proposal.id,
        proposal_type=proposal.proposal_type,
        status=proposal.status,
        runbook_id=proposal.runbook_id,
        source_incident_id=proposal.source_incident_id,
        incident_title=incident_title,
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


@router.get(
    "/runbook-proposals",
    response_model=list[RunbookProposalResponse],
)
async def list_runbook_proposals(
    status_filter: str = Query(default="pending", alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
    current_user: UserDBModel = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[RunbookProposalResponse]:
    if status_filter not in ("pending", "approved", "rejected", "all"):
        raise HTTPException(status_code=422, detail="Invalid proposal status")
    stmt = select(RunbookProposalDBModel).order_by(
        RunbookProposalDBModel.created_at.desc()
    )
    if status_filter != "all":
        stmt = stmt.where(RunbookProposalDBModel.status == status_filter)
    proposals = (await session.scalars(stmt.limit(limit))).all()
    return [await _proposal_response(session, proposal) for proposal in proposals]


async def _get_latest_version_number(
    session: AsyncSession, runbook_id: int
) -> int | None:
    return await session.scalar(
        select(func.max(RunbookVersionDBModel.version_number)).where(
            RunbookVersionDBModel.runbook_id == runbook_id
        )
    )


@router.post(
    "/runbook-proposals/{proposal_id}/approve",
    response_model=RunbookProposalResponse,
)
async def approve_runbook_proposal(
    proposal_id: int,
    request: RunbookProposalDecisionRequest | None = None,
    current_user: UserDBModel = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> RunbookProposalResponse:
    proposal = await session.get(RunbookProposalDBModel, proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Runbook proposal not found")
    if proposal.status != "pending":
        raise HTTPException(status_code=409, detail="Runbook proposal is no longer pending")

    content = request.content if request and request.content is not None else proposal.proposed_content
    title = request.title if request and request.title is not None else proposal.proposed_title
    if not content.strip() or not title.strip():
        raise HTTPException(status_code=422, detail="Title and content cannot be empty")
    embedding = await embed_text(f"{title}\n\n{content}")

    proposal = await session.scalar(
        select(RunbookProposalDBModel)
        .where(RunbookProposalDBModel.id == proposal_id)
        .with_for_update()
    )
    if proposal is None or proposal.status != "pending":
        raise HTTPException(status_code=409, detail="Runbook proposal is no longer pending")

    runbook = None
    latest_version_number = None
    if proposal.runbook_id is not None:
        runbook = await session.scalar(
            select(RunbookDBModel)
            .where(RunbookDBModel.id == proposal.runbook_id)
            .with_for_update()
        )
        if runbook is None:
            raise HTTPException(status_code=409, detail="Target runbook no longer exists")
        latest_version_number = await _get_latest_version_number(
            session, runbook.id
        )
        if latest_version_number != proposal.base_version_number:
            raise HTTPException(
                status_code=409,
                detail="Runbook changed after this proposal was created; refresh and review the latest version",
            )
        if (
            proposal.previous_content is not None
            and runbook.content != proposal.previous_content
        ):
            raise HTTPException(
                status_code=409,
                detail="Runbook content changed after this proposal was created",
            )

    incident = None
    if proposal.source_incident_id is not None:
        incident = await session.get(IncidentDBModel, proposal.source_incident_id)

    now = datetime.now(timezone.utc)
    if runbook is None:
        runbook = RunbookDBModel(
            title=title,
            content=content,
            content_size_bytes=len(content.encode("utf-8")),
            source_type="ai_generated",
            source_metadata={
                "generated_from_type": "incident",
                "generated_from_id": str(proposal.source_incident_id or ""),
            },
            is_draft=False,
            is_active=True,
            service_id=incident.service_id if incident is not None else None,
            embedding=embedding,
            last_verified_at=now,
        )
        if incident is not None and incident.service_id is not None:
            service = await session.get(TrackedServiceDBModel, incident.service_id)
            if service is not None:
                runbook.last_verified_deployment_count = service.deployment_count
        session.add(runbook)
        await session.flush()
    else:
        runbook.title = title
        runbook.content = content
        runbook.content_size_bytes = len(content.encode("utf-8"))
        runbook.embedding = embedding
        runbook.is_draft = False
        runbook.is_active = True
        runbook.needs_review = False
        runbook.review_reason = None
        runbook.last_verified_at = now
        if runbook.service_id is None and incident is not None:
            runbook.service_id = incident.service_id
        if runbook.service_id is not None:
            service = await session.get(TrackedServiceDBModel, runbook.service_id)
            if service is not None:
                runbook.last_verified_deployment_count = service.deployment_count

    proposal.status = "approved"
    proposal.reviewed_by = current_user.id
    proposal.reviewed_at = now
    proposal.proposed_title = title
    proposal.proposed_content = content
    proposal.change_summary = (
        request.change_summary
        if request and request.change_summary
        else proposal.change_summary or f"Approved proposal {proposal.id}"
    )
    await session.flush()

    await append_runbook_version(
        session,
        runbook_id=runbook.id,
        content=content,
        change_summary=proposal.change_summary,
        created_by=proposal.created_by,
        approved_by=current_user.id,
        approved_at=now,
        source_proposal_id=proposal.id,
    )
    await session.commit()
    await session.refresh(proposal)
    return await _proposal_response(session, proposal)


@router.post(
    "/runbook-proposals/{proposal_id}/reject",
    response_model=RunbookProposalResponse,
)
async def reject_runbook_proposal(
    proposal_id: int,
    request: RunbookProposalDecisionRequest,
    current_user: UserDBModel = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> RunbookProposalResponse:
    proposal = await session.scalar(
        select(RunbookProposalDBModel)
        .where(RunbookProposalDBModel.id == proposal_id)
        .with_for_update()
    )
    if proposal is None:
        raise HTTPException(status_code=404, detail="Runbook proposal not found")
    if proposal.status != "pending":
        raise HTTPException(status_code=409, detail="Runbook proposal is no longer pending")

    now = datetime.now(timezone.utc)
    proposal.status = "rejected"
    proposal.reviewed_by = current_user.id
    proposal.reviewed_at = now
    proposal.rejection_reason = request.rejection_reason
    if proposal.proposal_type == "REVIEW" and proposal.runbook_id is not None:
        runbook = await session.get(RunbookDBModel, proposal.runbook_id)
        if runbook is not None:
            runbook.needs_review = False
            runbook.review_reason = None
    await session.commit()
    await session.refresh(proposal)
    return await _proposal_response(session, proposal)


@router.get(
    "/runbooks/{runbook_id}/versions",
    response_model=list[RunbookVersionResponse],
)
async def list_runbook_versions(
    runbook_id: int,
    current_user: UserDBModel = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[RunbookVersionResponse]:
    if await session.get(RunbookDBModel, runbook_id) is None:
        raise HTTPException(status_code=404, detail="Runbook not found")
    versions = await session.scalars(
        select(RunbookVersionDBModel)
        .where(RunbookVersionDBModel.runbook_id == runbook_id)
        .order_by(RunbookVersionDBModel.version_number.desc())
    )
    return [
        RunbookVersionResponse.model_validate(version, from_attributes=True)
        for version in versions
    ]


@router.post(
    "/runbooks/{runbook_id}/versions/{version_id}/restore",
    response_model=RunbookVersionResponse,
)
async def restore_runbook_version(
    runbook_id: int,
    version_id: int,
    request: RunbookRestoreRequest,
    current_user: UserDBModel = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> RunbookVersionResponse:
    runbook = await session.scalar(
        select(RunbookDBModel)
        .where(RunbookDBModel.id == runbook_id)
        .with_for_update()
    )
    if runbook is None:
        raise HTTPException(status_code=404, detail="Runbook not found")
    source_version = await session.get(RunbookVersionDBModel, version_id)
    if source_version is None or source_version.runbook_id != runbook_id:
        raise HTTPException(status_code=404, detail="Runbook version not found")

    embedding = await embed_text(f"{runbook.title}\n\n{source_version.content}")
    now = datetime.now(timezone.utc)
    runbook.content = source_version.content
    runbook.content_size_bytes = len(source_version.content.encode("utf-8"))
    runbook.embedding = embedding
    runbook.needs_review = False
    runbook.review_reason = None
    runbook.last_verified_at = now
    if runbook.service_id is not None:
        service = await session.get(TrackedServiceDBModel, runbook.service_id)
        if service is not None:
            runbook.last_verified_deployment_count = service.deployment_count
    restored_version = await append_runbook_version(
        session,
        runbook_id=runbook.id,
        content=source_version.content,
        change_summary=(
            request.change_summary
            or f"Restored from version {source_version.version_number}"
        ),
        created_by=current_user.id,
        approved_by=current_user.id,
        approved_at=now,
        restored_from_version_id=source_version.id,
    )
    await session.commit()
    await session.refresh(restored_version)
    return RunbookVersionResponse.model_validate(
        restored_version, from_attributes=True
    )
