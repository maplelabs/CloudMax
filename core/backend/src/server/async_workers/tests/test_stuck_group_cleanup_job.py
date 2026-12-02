"""
Unit tests for server/async_workers/stuck_group_cleanup_job.py.
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.async_workers import stuck_group_cleanup_job


class AsyncSessionCtx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


@pytest.mark.asyncio
async def test_returns_zero_when_no_stuck_groups():
    session = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=result)

    with patch.object(stuck_group_cleanup_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        count = await stuck_group_cleanup_job.cleanup_stuck_groups_async()

    assert count == 0


@pytest.mark.asyncio
async def test_resets_stuck_groups_to_pending():
    stuck_group = MagicMock(id=1, group_name="g1", updated_at=datetime.now(timezone.utc) - timedelta(hours=3))

    session = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [stuck_group]
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()

    with patch.object(stuck_group_cleanup_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        count = await stuck_group_cleanup_job.cleanup_stuck_groups_async()

    assert count == 1
    assert stuck_group.triage_status == "pending"
    assert stuck_group.thread_id is None
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_raises_and_logs_on_exception():
    with patch.object(stuck_group_cleanup_job, "async_db_session", side_effect=RuntimeError("db down")):
        with pytest.raises(RuntimeError, match="db down"):
            await stuck_group_cleanup_job.cleanup_stuck_groups_async()


def test_run_stuck_group_cleanup_worker_returns_count():
    def _succeed(coro):
        coro.close()  # avoid "coroutine was never awaited" warning
        return 3

    with patch("asyncio.run", side_effect=_succeed) as mock_run:
        result = stuck_group_cleanup_job.run_stuck_group_cleanup_worker()

    assert result == 3
    mock_run.assert_called_once()


def test_run_stuck_group_cleanup_worker_reraises_on_failure():
    def _fail(coro):
        coro.close()  # avoid "coroutine was never awaited" warning
        raise RuntimeError("fail")

    with patch("asyncio.run", side_effect=_fail):
        with pytest.raises(RuntimeError, match="fail"):
            stuck_group_cleanup_job.run_stuck_group_cleanup_worker()
