"""
Unit tests for triage_remediation/group_remediation_job.py.

All DB sessions and the RemedyAgent are mocked so these tests run fully
offline and deterministically.
"""
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.models.api.enums import Status
from src.triage_remediation import group_remediation_job


class AsyncSessionCtx:
    """Minimal async context manager wrapping a mock session."""

    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


def make_session(get_result):
    session = MagicMock()
    session.get = AsyncMock(return_value=get_result)
    session.commit = AsyncMock()
    session.execute = AsyncMock()
    return session


@pytest.mark.asyncio
async def test_raises_when_group_not_found():
    session = make_session(None)
    with patch.object(
        group_remediation_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), pytest.raises(ValueError, match="Alert group 1 not found"):
        await group_remediation_job.run_group_remediation_analysis(1)


@pytest.mark.asyncio
async def test_marks_error_when_no_root_cause_summary():
    group = MagicMock(root_cause_summary=None)
    session = make_session(group)

    with patch.object(
        group_remediation_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ):
        await group_remediation_job.run_group_remediation_analysis(1)

    assert group.remediation_status == Status.ERROR.value
    session.commit.assert_awaited()


@pytest.mark.asyncio
async def test_successful_remediation_generation_updates_group_and_folds_cost():
    group = MagicMock(
        root_cause_summary="RCA text",
        group_name="db-cascade-incident",
        tokens_used=100,
        price_usd=Decimal("1.0000"),
        remediation_tokens_used=None,
        remediation_price_usd=None,
    )
    session = make_session(group)
    session.scalars = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))

    plan = MagicMock()
    plan.model_dump.return_value = {"summary": "s", "steps": [MagicMock()]}
    plan.steps = [MagicMock()]
    remedy_result = MagicMock(plan=plan, tokens_used=50, price_usd=0.25)

    mock_agent = MagicMock()
    mock_agent.generate_remediation_plan = AsyncMock(return_value=remedy_result)

    with patch.object(
        group_remediation_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(group_remediation_job, "RemedyAgent", return_value=mock_agent), patch.object(
        group_remediation_job, "clear_remediation_step_approvals", new=AsyncMock()
    ) as mock_clear:
        await group_remediation_job.run_group_remediation_analysis(1)

    assert group.remediation_status == Status.SUCCESS.value
    assert group.remediation_steps == plan.model_dump.return_value
    # Dedicated Phase 3 remediation-cost columns hold just this run's cost...
    assert group.remediation_tokens_used == 50
    assert group.remediation_price_usd == Decimal("0.25")
    # ...while the combined totals keep accumulating RCA + remediation cost.
    assert group.tokens_used == 150
    assert group.price_usd == Decimal("1.0000") + Decimal("0.25")
    # Regenerating the plan must wipe stale approvals for the (stable) group_id
    # before the new plan is saved, so old decisions can't leak onto new steps.
    mock_clear.assert_awaited_once_with(session, group_remediation_job.RemediationSubjectType.GROUP, group.id)


@pytest.mark.asyncio
async def test_regenerating_remediation_does_not_double_count_previous_cost():
    """
    Regenerating a plan for the same group_id (via /regenerate, or a group
    retriage) must replace -- not add to -- the previous remediation cost
    contribution inside the combined tokens_used/price_usd totals.
    """
    group = MagicMock(
        root_cause_summary="RCA text",
        group_name="db-cascade-incident",
        # Combined totals already include a prior remediation run's cost (30 tokens, $0.10).
        tokens_used=130,
        price_usd=Decimal("1.1000"),
        remediation_tokens_used=30,
        remediation_price_usd=Decimal("0.1000"),
    )
    session = make_session(group)
    session.scalars = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))

    plan = MagicMock()
    plan.model_dump.return_value = {"summary": "s", "steps": [MagicMock()]}
    plan.steps = [MagicMock()]
    remedy_result = MagicMock(plan=plan, tokens_used=50, price_usd=0.25)

    mock_agent = MagicMock()
    mock_agent.generate_remediation_plan = AsyncMock(return_value=remedy_result)

    with patch.object(
        group_remediation_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(group_remediation_job, "RemedyAgent", return_value=mock_agent), patch.object(
        group_remediation_job, "clear_remediation_step_approvals", new=AsyncMock()
    ):
        await group_remediation_job.run_group_remediation_analysis(1)

    # New remediation cost replaces the old one in the dedicated columns...
    assert group.remediation_tokens_used == 50
    assert group.remediation_price_usd == Decimal("0.25")
    # ...and the combined totals reflect RCA cost (100 / $1.00) + the *new*
    # remediation cost only -- the old 30 tokens / $0.10 contribution is gone.
    assert group.tokens_used == 150
    assert group.price_usd == Decimal("1.0000") + Decimal("0.25")


@pytest.mark.asyncio
async def test_remedy_agent_failure_marks_status_error():
    group = MagicMock(root_cause_summary="RCA text", group_name="g")
    session = make_session(group)
    session.scalars = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))

    mock_agent = MagicMock()
    mock_agent.generate_remediation_plan = AsyncMock(side_effect=RuntimeError("LLM failed"))

    with patch.object(
        group_remediation_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(group_remediation_job, "RemedyAgent", return_value=mock_agent):
        await group_remediation_job.run_group_remediation_analysis(1)

    assert group.remediation_status == Status.ERROR.value


def test_enqueue_group_remediation_job_uses_dedicated_queue():
    mock_queue = MagicMock()
    mock_job = MagicMock(id="job-456")
    mock_queue.enqueue.return_value = mock_job

    with patch.object(
        group_remediation_job, "get_queue", return_value=mock_queue
    ) as mock_get_queue:
        job_id = group_remediation_job.enqueue_group_remediation_job(group_id=1)

    mock_get_queue.assert_called_once_with("group_remediations")
    mock_queue.enqueue.assert_called_once()
    assert job_id == "job-456"


def test_enqueue_group_remediation_job_reraises_on_failure():
    with patch.object(group_remediation_job, "get_queue", side_effect=RuntimeError("redis down")):
        with pytest.raises(RuntimeError, match="redis down"):
            group_remediation_job.enqueue_group_remediation_job(group_id=1)
