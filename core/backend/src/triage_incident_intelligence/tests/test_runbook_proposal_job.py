"""
Unit tests for triage_incident_intelligence/runbook_proposal_job.py.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.triage_incident_intelligence import runbook_proposal_job


class AsyncSessionCtx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


@pytest.mark.asyncio
async def test_commits_when_proposal_created():
    session = MagicMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    proposal = MagicMock(id=5)

    with patch.object(
        runbook_proposal_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        runbook_proposal_job, "maybe_auto_propose_runbook", new=AsyncMock(return_value=proposal)
    ) as mock_maybe:
        await runbook_proposal_job.run_runbook_proposal_job(1)

    mock_maybe.assert_awaited_once_with(session, 1)
    session.commit.assert_awaited_once()
    session.rollback.assert_not_called()


@pytest.mark.asyncio
async def test_commits_when_proposal_skipped():
    """maybe_auto_propose_runbook returning None (not eligible yet) is a normal,
    expected outcome -- must still commit (no pending write to discard) and never raise."""
    session = MagicMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    with patch.object(
        runbook_proposal_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        runbook_proposal_job, "maybe_auto_propose_runbook", new=AsyncMock(return_value=None)
    ):
        await runbook_proposal_job.run_runbook_proposal_job(1)

    session.commit.assert_awaited_once()
    session.rollback.assert_not_called()


@pytest.mark.asyncio
async def test_rolls_back_and_swallows_exception():
    session = MagicMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    with patch.object(
        runbook_proposal_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        runbook_proposal_job, "maybe_auto_propose_runbook",
        new=AsyncMock(side_effect=RuntimeError("LLM formatting error")),
    ):
        # Must not raise -- this job's own failures never touch triage/incident-sync status.
        await runbook_proposal_job.run_runbook_proposal_job(1)

    session.commit.assert_not_called()
    session.rollback.assert_awaited_once()


def test_execute_runbook_proposal_job_swallows_exceptions():
    with patch("asyncio.run", side_effect=RuntimeError("boom")):
        runbook_proposal_job.execute_runbook_proposal_job(1)


def test_enqueue_runbook_proposal_job_uses_dedicated_queue():
    mock_queue = MagicMock()
    mock_job = MagicMock(id="job-1")
    mock_queue.enqueue.return_value = mock_job

    with patch.object(runbook_proposal_job, "get_queue", return_value=mock_queue) as mock_get_queue:
        job_id = runbook_proposal_job.enqueue_runbook_proposal_job(1)

    mock_get_queue.assert_called_once_with("incidents_to_propose_runbooks")
    mock_queue.enqueue.assert_called_once_with(
        runbook_proposal_job.execute_runbook_proposal_job, incident_id=1, job_timeout="10m"
    )
    assert job_id == "job-1"


def test_enqueue_runbook_proposal_job_reraises_on_failure():
    with patch.object(runbook_proposal_job, "get_queue", side_effect=RuntimeError("redis down")):
        with pytest.raises(RuntimeError, match="redis down"):
            runbook_proposal_job.enqueue_runbook_proposal_job(1)
