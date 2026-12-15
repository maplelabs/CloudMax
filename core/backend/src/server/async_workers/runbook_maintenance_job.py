import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select

from src.server.apis_v1.dependencies import async_db_session
from src.server.models.db import RunbookDBModel, TrackedServiceDBModel
from src.server.services.runbook_generation import create_runbook_review_proposal

logger = logging.getLogger(__name__)


async def scan_runbooks_for_review_async() -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=90)
    unused = func.coalesce(
        RunbookDBModel.last_used_at,
        RunbookDBModel.created_at,
    ) < cutoff
    deployment_change = (
        TrackedServiceDBModel.id.is_not(None)
        & (
            TrackedServiceDBModel.deployment_count
            - RunbookDBModel.last_verified_deployment_count
            >= RunbookDBModel.significant_deployment_threshold
        )
    )
    stmt = (
        select(RunbookDBModel, TrackedServiceDBModel.deployment_count)
        .outerjoin(
            TrackedServiceDBModel,
            RunbookDBModel.service_id == TrackedServiceDBModel.id,
        )
        .where(
            RunbookDBModel.is_draft.is_(False),
            RunbookDBModel.is_active.is_(True),
            RunbookDBModel.needs_review.is_(False),
            or_(unused, deployment_change),
        )
        .order_by(RunbookDBModel.updated_at.asc())
    )

    created = 0
    async with async_db_session() as session:
        rows = (await session.execute(stmt)).all()
        for runbook, deployment_count in rows:
            reasons = []
            last_use = runbook.last_used_at or runbook.created_at
            if last_use < cutoff:
                reasons.append(
                    f"No recorded use in 90 days (last used: {last_use.isoformat()})"
                )
            if (
                deployment_count is not None
                and deployment_count - runbook.last_verified_deployment_count
                >= runbook.significant_deployment_threshold
            ):
                reasons.append(
                    f"Service has {deployment_count - runbook.last_verified_deployment_count} "
                    "deployments since the last verification"
                )
            proposal = await create_runbook_review_proposal(
                session,
                runbook,
                "; ".join(reasons),
            )
            if proposal is not None:
                created += 1
        await session.commit()

    logger.info("Queued %d runbook review proposals", created)
    return created


def scan_runbooks_for_review() -> int:
    return asyncio.run(scan_runbooks_for_review_async())
