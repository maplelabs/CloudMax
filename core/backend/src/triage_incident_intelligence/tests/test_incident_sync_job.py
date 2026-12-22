"""
Unit tests for triage_incident_intelligence/incident_sync_job.py.

All DB sessions and incident-intelligence helpers are mocked so these tests run
fully offline and deterministically.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.models.api.enums import Status
from src.triage_incident_intelligence import incident_sync_job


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
    return session


@pytest.mark.asyncio
async def test_raises_when_triage_not_found():
    session = make_session([None])
    with patch.object(incident_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        with pytest.raises(ValueError, match="Triage record 1 not found"):
            await incident_sync_job.run_incident_sync(1)


@pytest.mark.asyncio
async def test_marks_error_on_malformed_rca_json_without_raising():
    """A malformed RCA JSON must never propagate as an exception -- the triage
    itself is already SUCCESS and must stay that way; only
    incident_intelligence_status reflects this job's own outcome."""
    triage_record = MagicMock(root_cause_summary="not valid json at all", incident_intelligence_status=None)
    session = make_session([triage_record])

    with patch.object(
        incident_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        incident_sync_job, "ensure_incident_for_alert"
    ) as mock_ensure:
        await incident_sync_job.run_incident_sync(1)

    assert triage_record.incident_intelligence_status == Status.ERROR
    mock_ensure.assert_not_called()
    session.commit.assert_awaited()


@pytest.mark.asyncio
async def test_marks_error_when_alert_not_found():
    triage_record = MagicMock(
        root_cause_summary='{"root_cause_summary": "db outage", "evidence_collected": [], '
        '"confidence_level": "High", "confidence_reasoning": "x", "resolution_steps": []}',
        alert_id=5,
        incident_intelligence_status=None,
    )
    session = make_session([triage_record, None])

    with patch.object(incident_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        await incident_sync_job.run_incident_sync(1)

    assert triage_record.incident_intelligence_status == Status.ERROR


@pytest.mark.asyncio
async def test_marks_error_when_ensure_incident_raises():
    """Embedding/DB failure inside ensure_incident_for_alert must be caught and
    turned into incident_intelligence_status=ERROR, never propagated."""
    triage_record = MagicMock(
        root_cause_summary='{"root_cause_summary": "db outage", "evidence_collected": [], '
        '"confidence_level": "High", "confidence_reasoning": "x", "resolution_steps": []}',
        alert_id=5,
        incident_intelligence_status=None,
    )
    alert = MagicMock(id=5)
    session = make_session([triage_record, alert])

    with patch.object(
        incident_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        incident_sync_job, "ensure_incident_for_alert", new=AsyncMock(side_effect=RuntimeError("embedding down"))
    ):
        await incident_sync_job.run_incident_sync(1)

    assert triage_record.incident_intelligence_status == Status.ERROR


@pytest.mark.asyncio
async def test_success_path_syncs_incident_rca():
    triage_record = MagicMock(
        root_cause_summary='{"root_cause_summary": "db outage", "evidence_collected": [], '
        '"confidence_level": "High", "confidence_reasoning": "x", "resolution_steps": []}',
        alert_id=5,
        incident_intelligence_status=None,
    )
    alert = MagicMock(id=5)
    session = make_session([triage_record, alert])

    incident = MagicMock(id=42)

    with patch.object(
        incident_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        incident_sync_job, "ensure_incident_for_alert",
        new=AsyncMock(return_value=(incident, [], [])),
    ) as mock_ensure, patch.object(
        incident_sync_job, "update_incident_rca", new=AsyncMock()
    ) as mock_update, patch(
        "src.triage_incident_intelligence.enqueue_runbook_proposal_job",
        return_value="proposal-job-1",
    ) as mock_enqueue_proposal:
        await incident_sync_job.run_incident_sync(1)

    mock_ensure.assert_awaited_once_with(session, alert)
    mock_update.assert_awaited_once()
    assert mock_update.call_args.args[1] == 42
    assert triage_record.incident_intelligence_status == Status.SUCCESS
    mock_enqueue_proposal.assert_called_once_with(incident_id=42)


@pytest.mark.asyncio
async def test_success_path_survives_runbook_proposal_enqueue_failure():
    """A failure enqueuing the runbook-proposal job must never flip an
    already-committed incident_intelligence_status=SUCCESS back to ERROR."""
    triage_record = MagicMock(
        root_cause_summary='{"root_cause_summary": "db outage", "evidence_collected": [], '
        '"confidence_level": "High", "confidence_reasoning": "x", "resolution_steps": []}',
        alert_id=5,
        incident_intelligence_status=None,
    )
    alert = MagicMock(id=5)
    session = make_session([triage_record, alert])

    incident = MagicMock(id=42)

    with patch.object(
        incident_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        incident_sync_job, "ensure_incident_for_alert",
        new=AsyncMock(return_value=(incident, [], [])),
    ), patch.object(
        incident_sync_job, "update_incident_rca", new=AsyncMock()
    ), patch(
        "src.triage_incident_intelligence.enqueue_runbook_proposal_job",
        side_effect=RuntimeError("redis down"),
    ):
        await incident_sync_job.run_incident_sync(1)

    assert triage_record.incident_intelligence_status == Status.SUCCESS


def test_execute_incident_sync_job_swallows_exceptions():
    with patch("asyncio.run", side_effect=RuntimeError("boom")):
        # Must not raise -- this is the RQ entrypoint and must never crash the worker.
        incident_sync_job.execute_incident_sync_job(1)


def test_enqueue_incident_sync_job_uses_dedicated_queue():
    mock_queue = MagicMock()
    mock_job = MagicMock(id="job-1")
    mock_queue.enqueue.return_value = mock_job

    with patch.object(incident_sync_job, "get_queue", return_value=mock_queue) as mock_get_queue:
        job_id = incident_sync_job.enqueue_incident_sync_job(1)

    mock_get_queue.assert_called_once_with("triages_to_sync_incidents")
    mock_queue.enqueue.assert_called_once_with(
        incident_sync_job.execute_incident_sync_job, triage_id=1, job_timeout="10m"
    )
    assert job_id == "job-1"


def test_enqueue_incident_sync_job_reraises_on_failure():
    with patch.object(incident_sync_job, "get_queue", side_effect=RuntimeError("redis down")):
        with pytest.raises(RuntimeError, match="redis down"):
            incident_sync_job.enqueue_incident_sync_job(1)
