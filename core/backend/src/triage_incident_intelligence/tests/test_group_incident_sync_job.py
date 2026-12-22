"""
Unit tests for triage_incident_intelligence/group_incident_sync_job.py.

All DB sessions and incident-intelligence helpers are mocked so these tests run
fully offline and deterministically.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.models.api.enums import Status
from src.triage_incident_intelligence import group_incident_sync_job


class AsyncSessionCtx:
    """Minimal async context manager wrapping a mock session."""

    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


def make_session(get_result, scalars_result=None):
    session = MagicMock()
    session.get = AsyncMock(return_value=get_result)
    session.commit = AsyncMock()
    scalars_return = MagicMock()
    scalars_return.all.return_value = scalars_result or []
    session.scalars = AsyncMock(return_value=scalars_return)
    return session


@pytest.mark.asyncio
async def test_raises_when_group_not_found():
    session = make_session(None)
    with patch.object(
        group_incident_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ):
        with pytest.raises(ValueError, match="Alert group 1 not found"):
            await group_incident_sync_job.run_group_incident_sync(1)


@pytest.mark.asyncio
async def test_marks_error_on_malformed_rca_json_without_raising_or_touching_triage_status():
    """A malformed RCA JSON must never propagate as an exception, and must never
    touch group.triage_status -- it is already 'completed' and stays that way.
    This closes the retry-storm gap: this job's own failures are isolated from
    the group triage job's retry_count/triage_status machinery entirely."""
    group = MagicMock(
        id=1,
        root_cause_summary="not valid json at all",
        triage_status="completed",
        incident_intelligence_status=None,
    )
    session = make_session(group)

    with patch.object(
        group_incident_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        group_incident_sync_job, "ensure_incident_for_group"
    ) as mock_ensure:
        await group_incident_sync_job.run_group_incident_sync(1)

    assert group.incident_intelligence_status == Status.ERROR.value
    assert group.triage_status == "completed"
    mock_ensure.assert_not_called()


@pytest.mark.asyncio
async def test_marks_error_when_no_alerts_found():
    group = MagicMock(
        id=1,
        root_cause_summary='{"root_cause_summary": "db outage", "evidence_collected": [], '
        '"confidence_level": "High", "confidence_reasoning": "x", "resolution_steps": []}',
        triage_status="completed",
        incident_intelligence_status=None,
    )
    session = make_session(group, scalars_result=[])

    with patch.object(
        group_incident_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ):
        await group_incident_sync_job.run_group_incident_sync(1)

    assert group.incident_intelligence_status == Status.ERROR.value


@pytest.mark.asyncio
async def test_marks_error_when_ensure_incident_raises():
    group = MagicMock(
        id=1,
        root_cause_summary='{"root_cause_summary": "db outage", "evidence_collected": [], '
        '"confidence_level": "High", "confidence_reasoning": "x", "resolution_steps": []}',
        triage_status="completed",
        incident_intelligence_status=None,
    )
    alert = MagicMock(id=5)
    session = make_session(group, scalars_result=[alert])

    with patch.object(
        group_incident_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        group_incident_sync_job, "ensure_incident_for_group",
        new=AsyncMock(side_effect=RuntimeError("embedding down")),
    ):
        await group_incident_sync_job.run_group_incident_sync(1)

    assert group.incident_intelligence_status == Status.ERROR.value
    assert group.triage_status == "completed"


@pytest.mark.asyncio
async def test_success_path_syncs_incident_rca():
    group = MagicMock(
        id=1,
        root_cause_summary='{"root_cause_summary": "db outage", "evidence_collected": [], '
        '"confidence_level": "High", "confidence_reasoning": "x", "resolution_steps": []}',
        triage_status="completed",
        incident_intelligence_status=None,
    )
    alert = MagicMock(id=5)
    session = make_session(group, scalars_result=[alert])

    incident = MagicMock(id=42)

    with patch.object(
        group_incident_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        group_incident_sync_job, "ensure_incident_for_group",
        new=AsyncMock(return_value=(incident, [], [])),
    ) as mock_ensure, patch.object(
        group_incident_sync_job, "update_incident_rca", new=AsyncMock()
    ) as mock_update, patch(
        "src.triage_incident_intelligence.enqueue_runbook_proposal_job",
        return_value="proposal-job-1",
    ) as mock_enqueue_proposal:
        await group_incident_sync_job.run_group_incident_sync(1)

    mock_ensure.assert_awaited_once_with(session, group, [alert])
    mock_update.assert_awaited_once()
    assert mock_update.call_args.args[1] == 42
    assert group.incident_intelligence_status == Status.SUCCESS.value
    assert group.triage_status == "completed"
    mock_enqueue_proposal.assert_called_once_with(incident_id=42)


@pytest.mark.asyncio
async def test_success_path_survives_runbook_proposal_enqueue_failure():
    """A failure enqueuing the runbook-proposal job must never flip an
    already-committed incident_intelligence_status=SUCCESS back to ERROR, and must
    never touch group.triage_status."""
    group = MagicMock(
        id=1,
        root_cause_summary='{"root_cause_summary": "db outage", "evidence_collected": [], '
        '"confidence_level": "High", "confidence_reasoning": "x", "resolution_steps": []}',
        triage_status="completed",
        incident_intelligence_status=None,
    )
    alert = MagicMock(id=5)
    session = make_session(group, scalars_result=[alert])

    incident = MagicMock(id=42)

    with patch.object(
        group_incident_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        group_incident_sync_job, "ensure_incident_for_group",
        new=AsyncMock(return_value=(incident, [], [])),
    ), patch.object(
        group_incident_sync_job, "update_incident_rca", new=AsyncMock()
    ), patch(
        "src.triage_incident_intelligence.enqueue_runbook_proposal_job",
        side_effect=RuntimeError("redis down"),
    ):
        await group_incident_sync_job.run_group_incident_sync(1)

    assert group.incident_intelligence_status == Status.SUCCESS.value
    assert group.triage_status == "completed"


def test_execute_group_incident_sync_job_swallows_exceptions():
    with patch("asyncio.run", side_effect=RuntimeError("boom")):
        # Must not raise -- this is the RQ entrypoint and must never crash the worker.
        group_incident_sync_job.execute_group_incident_sync_job(1)


def test_enqueue_group_incident_sync_job_uses_dedicated_queue():
    mock_queue = MagicMock()
    mock_job = MagicMock(id="job-1")
    mock_queue.enqueue.return_value = mock_job

    with patch.object(group_incident_sync_job, "get_queue", return_value=mock_queue) as mock_get_queue:
        job_id = group_incident_sync_job.enqueue_group_incident_sync_job(1)

    mock_get_queue.assert_called_once_with("group_incident_sync")
    mock_queue.enqueue.assert_called_once_with(
        group_incident_sync_job.execute_group_incident_sync_job, group_id=1, job_timeout="10m"
    )
    assert job_id == "job-1"


def test_enqueue_group_incident_sync_job_reraises_on_failure():
    with patch.object(group_incident_sync_job, "get_queue", side_effect=RuntimeError("redis down")):
        with pytest.raises(RuntimeError, match="redis down"):
            group_incident_sync_job.enqueue_group_incident_sync_job(1)
