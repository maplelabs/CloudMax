"""
Unit tests for server/async_workers/cleanup_job.py.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.async_workers import cleanup_job


class AsyncSessionCtx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


class AsyncCheckpointerCtx:
    def __init__(self, checkpointer):
        self.checkpointer = checkpointer

    async def __aenter__(self):
        return self.checkpointer

    async def __aexit__(self, *args):
        return False


@pytest.mark.asyncio
async def test_cleanup_returns_zero_stats_when_no_triage_ids():
    stats = await cleanup_job.cleanup_triages_and_checkpoints([])
    assert stats == {
        "triages_deleted": 0,
        "checkpoints_deleted": 0,
        "remediation_approvals_deleted": 0,
        "errors": 0,
    }


@pytest.mark.asyncio
async def test_cleanup_deletes_triages_and_checkpoints():
    thread_session = MagicMock()
    thread_result = MagicMock()
    thread_result.fetchall.return_value = [("thread-1",)]
    thread_session.execute = AsyncMock(return_value=thread_result)

    delete_session = MagicMock()
    approvals_delete_result = MagicMock(rowcount=2)
    triage_delete_result = MagicMock(rowcount=1)
    delete_session.execute = AsyncMock(side_effect=[approvals_delete_result, triage_delete_result])
    delete_session.commit = AsyncMock()

    sessions = [AsyncSessionCtx(thread_session), AsyncSessionCtx(delete_session)]

    mock_checkpointer = MagicMock()
    mock_checkpointer.setup = AsyncMock()
    mock_checkpointer.adelete_thread = AsyncMock()

    with patch.object(cleanup_job, "async_db_session", side_effect=sessions), \
         patch.dict("os.environ", {"POSTGRES_CHECKPOINTER_CONN_STRING": "postgresql://x"}, clear=False), \
         patch.object(cleanup_job.AsyncPostgresSaver, "from_conn_string",
                      return_value=AsyncCheckpointerCtx(mock_checkpointer)):
        stats = await cleanup_job.cleanup_triages_and_checkpoints([1])

    assert stats["triages_deleted"] == 1
    assert stats["remediation_approvals_deleted"] == 2
    assert stats["checkpoints_deleted"] == 1
    assert stats["errors"] == 0
    mock_checkpointer.adelete_thread.assert_awaited_once_with("thread-1")
    # Both the approvals delete and the triage delete must run in the same
    # transaction/session, not leave orphaned remediation_step_approvals behind.
    assert delete_session.execute.await_count == 2


@pytest.mark.asyncio
async def test_cleanup_skips_checkpoint_cleanup_when_conn_string_missing():
    thread_session = MagicMock()
    thread_result = MagicMock()
    thread_result.fetchall.return_value = [("thread-1",)]
    thread_session.execute = AsyncMock(return_value=thread_result)

    delete_session = MagicMock()
    approvals_delete_result = MagicMock(rowcount=0)
    triage_delete_result = MagicMock(rowcount=1)
    delete_session.execute = AsyncMock(side_effect=[approvals_delete_result, triage_delete_result])
    delete_session.commit = AsyncMock()

    sessions = [AsyncSessionCtx(thread_session), AsyncSessionCtx(delete_session)]

    with patch.object(cleanup_job, "async_db_session", side_effect=sessions), \
         patch.dict("os.environ", {}, clear=True):
        stats = await cleanup_job.cleanup_triages_and_checkpoints([1])

    assert stats["checkpoints_deleted"] == 0
    assert stats["errors"] == 0


def test_execute_cleanup_job_reraises_on_failure():
    def _fail(coro):
        coro.close()  # avoid "coroutine was never awaited" warning
        raise RuntimeError("fail")

    with patch.object(cleanup_job, "get_current_job", return_value=None), \
         patch("asyncio.run", side_effect=_fail):
        with pytest.raises(RuntimeError, match="fail"):
            cleanup_job.execute_cleanup_job([1])


def test_enqueue_cleanup_job_skips_when_no_triage_ids():
    assert cleanup_job.enqueue_cleanup_job([]) == ""


def test_enqueue_cleanup_job_returns_job_id():
    mock_job = MagicMock(id="job-1")
    mock_queue = MagicMock()
    mock_queue.enqueue.return_value = mock_job

    with patch.object(cleanup_job, "get_queue", return_value=mock_queue):
        job_id = cleanup_job.enqueue_cleanup_job([1, 2], depends_on_job_id="prev-job")

    assert job_id == "job-1"
    _, kwargs = mock_queue.enqueue.call_args
    assert kwargs["depends_on"] == "prev-job"
