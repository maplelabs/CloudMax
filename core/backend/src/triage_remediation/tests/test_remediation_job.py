"""
Unit tests for triage_remediation/remediation_job.py.

All DB sessions and the RemedyAgent are mocked so these tests run fully
offline and deterministically.
"""
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.models.api.enums import Status
from src.triage_remediation import remediation_job


class AsyncSessionCtx:
    """Minimal async context manager wrapping a mock session."""

    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


def make_session(get_results):
    session = MagicMock()
    session.get = AsyncMock(side_effect=get_results)
    session.commit = AsyncMock()
    session.execute = AsyncMock()
    return session


@pytest.mark.asyncio
async def test_raises_when_triage_not_found():
    session = make_session([None])
    with patch.object(remediation_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        with pytest.raises(ValueError, match="Triage record 1 not found"):
            await remediation_job.run_remediation_analysis(1)


@pytest.mark.asyncio
async def test_marks_error_when_no_root_cause_summary():
    triage_record = MagicMock(root_cause_summary=None)
    session = make_session([triage_record])

    with patch.object(remediation_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        await remediation_job.run_remediation_analysis(1)

    assert triage_record.remediation_status == Status.ERROR
    session.commit.assert_awaited()


@pytest.mark.asyncio
async def test_raises_when_alert_not_found():
    triage_record = MagicMock(root_cause_summary="RCA text", alert_id=5)
    session = make_session([triage_record, None])

    with patch.object(remediation_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        with pytest.raises(ValueError, match="Alert 5 not found for triage 1"):
            await remediation_job.run_remediation_analysis(1)


@pytest.mark.asyncio
async def test_successful_remediation_generation_updates_record_and_folds_cost():
    triage_record = MagicMock(
        root_cause_summary="RCA text",
        alert_id=5,
        tokens_used=100,
        price_usd=Decimal("1.0000"),
        remediation_tokens_used=None,
        remediation_price_usd=None,
    )
    alert = MagicMock(payload={"labels": {"alertname": "HighCPU"}})
    session = make_session([triage_record, alert])

    plan = MagicMock()
    plan.model_dump.return_value = {"summary": "s", "steps": [MagicMock(), MagicMock()]}
    plan.steps = [MagicMock(), MagicMock()]
    remedy_result = MagicMock(plan=plan, tokens_used=50, price_usd=0.25)

    mock_agent = MagicMock()
    mock_agent.generate_remediation_plan = AsyncMock(return_value=remedy_result)

    with patch.object(
        remediation_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(remediation_job, "RemedyAgent", return_value=mock_agent), patch.object(
        remediation_job, "clear_remediation_step_approvals", new=AsyncMock()
    ) as mock_clear:
        await remediation_job.run_remediation_analysis(1)

    assert triage_record.remediation_status == Status.SUCCESS
    assert triage_record.remediation_steps == plan.model_dump.return_value
    # Dedicated Phase 3 remediation-cost columns hold just this run's cost...
    assert triage_record.remediation_tokens_used == 50
    assert triage_record.remediation_price_usd == Decimal("0.25")
    # ...while the combined totals keep accumulating RCA + remediation cost.
    assert triage_record.tokens_used == 150
    assert triage_record.price_usd == Decimal("1.0000") + Decimal("0.25")
    mock_clear.assert_awaited_once_with(session, remediation_job.RemediationSubjectType.ALERT, 1)


@pytest.mark.asyncio
async def test_regenerating_remediation_does_not_double_count_previous_cost():
    """
    Regenerating a plan for the same triage_id (via /regenerate) must replace --
    not add to -- the previous remediation cost contribution inside the combined
    tokens_used/price_usd totals.
    """
    triage_record = MagicMock(
        root_cause_summary="RCA text",
        alert_id=5,
        # Combined totals already include a prior remediation run's cost (30 tokens, $0.10).
        tokens_used=130,
        price_usd=Decimal("1.1000"),
        remediation_tokens_used=30,
        remediation_price_usd=Decimal("0.1000"),
    )
    alert = MagicMock(payload={"labels": {"alertname": "HighCPU"}})
    session = make_session([triage_record, alert])

    plan = MagicMock()
    plan.model_dump.return_value = {"summary": "s", "steps": [MagicMock()]}
    plan.steps = [MagicMock()]
    remedy_result = MagicMock(plan=plan, tokens_used=50, price_usd=0.25)

    mock_agent = MagicMock()
    mock_agent.generate_remediation_plan = AsyncMock(return_value=remedy_result)

    with patch.object(
        remediation_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(remediation_job, "RemedyAgent", return_value=mock_agent), patch.object(
        remediation_job, "clear_remediation_step_approvals", new=AsyncMock()
    ):
        await remediation_job.run_remediation_analysis(1)

    assert triage_record.remediation_tokens_used == 50
    assert triage_record.remediation_price_usd == Decimal("0.25")
    # Combined totals reflect RCA cost (100 / $1.00) + the *new* remediation cost
    # only -- the old 30 tokens / $0.10 contribution is gone.
    assert triage_record.tokens_used == 150
    assert triage_record.price_usd == Decimal("1.0000") + Decimal("0.25")


@pytest.mark.asyncio
async def test_remedy_agent_failure_marks_status_error():
    triage_record = MagicMock(root_cause_summary="RCA text", alert_id=5)
    alert = MagicMock(payload={})
    session = make_session([triage_record, alert])

    mock_agent = MagicMock()
    mock_agent.generate_remediation_plan = AsyncMock(side_effect=RuntimeError("LLM failed"))

    with patch.object(
        remediation_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(remediation_job, "RemedyAgent", return_value=mock_agent):
        await remediation_job.run_remediation_analysis(1)

    assert triage_record.remediation_status == Status.ERROR


def test_enqueue_remediation_job_uses_dedicated_queue():
    mock_queue = MagicMock()
    mock_job = MagicMock(id="job-123")
    mock_queue.enqueue.return_value = mock_job

    with patch.object(remediation_job, "get_queue", return_value=mock_queue) as mock_get_queue:
        job_id = remediation_job.enqueue_remediation_job(triage_id=1)

    mock_get_queue.assert_called_once_with("triages_to_remediate")
    mock_queue.enqueue.assert_called_once()
    assert job_id == "job-123"


def test_enqueue_remediation_job_reraises_on_failure():
    with patch.object(remediation_job, "get_queue", side_effect=RuntimeError("redis down")):
        with pytest.raises(RuntimeError, match="redis down"):
            remediation_job.enqueue_remediation_job(triage_id=1)
