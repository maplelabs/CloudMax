"""
Unit tests for server/async_workers/batch_grouping_job.py.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.async_workers import batch_grouping_job


class AsyncSessionCtx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


@pytest.mark.asyncio
async def test_skips_when_alert_grouping_disabled():
    with patch(
        "src.server.utilities.config.is_alert_grouping_enabled",
        new=AsyncMock(return_value=False),
    ):
        stats = await batch_grouping_job.batch_grouping_from_db_async()

    assert stats == {}


@pytest.mark.asyncio
async def test_returns_empty_when_no_ungrouped_alerts():
    session = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=result)

    config = MagicMock(ungrouped_alerts_lookback_hours=24, max_alerts_per_batch=50)

    with patch(
        "src.server.utilities.config.is_alert_grouping_enabled",
        new=AsyncMock(return_value=True),
    ), patch(
        "src.server.utilities.grouping_config.get_grouping_config_async",
        new=AsyncMock(return_value=config),
    ), patch.object(
        batch_grouping_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ):
        stats = await batch_grouping_job.batch_grouping_from_db_async()

    assert stats == {}


@pytest.mark.asyncio
async def test_processes_batch_when_ungrouped_alerts_found():
    alert = MagicMock(id=1)
    session = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [alert]
    session.execute = AsyncMock(return_value=result)

    config = MagicMock(ungrouped_alerts_lookback_hours=24, max_alerts_per_batch=50)
    stats_result = {"groups_needing_triage": [10]}

    with patch(
        "src.server.utilities.config.is_alert_grouping_enabled",
        new=AsyncMock(return_value=True),
    ), patch(
        "src.server.utilities.grouping_config.get_grouping_config_async",
        new=AsyncMock(return_value=config),
    ), patch.object(
        batch_grouping_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        batch_grouping_job,
        "process_batch_alerts_for_grouping_async",
        new=AsyncMock(return_value=stats_result),
    ) as mock_process:
        stats = await batch_grouping_job.batch_grouping_from_db_async()

    mock_process.assert_awaited_once_with([1])
    assert stats == stats_result


@pytest.mark.asyncio
async def test_batch_grouping_raises_and_logs_on_exception():
    with patch(
        "src.server.utilities.config.is_alert_grouping_enabled",
        new=AsyncMock(side_effect=RuntimeError("config error")),
    ):
        with pytest.raises(RuntimeError, match="config error"):
            await batch_grouping_job.batch_grouping_from_db_async()


def test_run_batch_grouping_worker_reraises_on_failure():
    def _fail(coro):
        coro.close()
        raise RuntimeError("fail")

    with patch("asyncio.run", side_effect=_fail):
        with pytest.raises(RuntimeError, match="fail"):
            batch_grouping_job.run_batch_grouping_worker()


def test_run_batch_grouping_worker_success():
    def _succeed(coro):
        coro.close()
        return {}

    with patch("asyncio.run", side_effect=_succeed) as mock_run:
        batch_grouping_job.run_batch_grouping_worker()

    mock_run.assert_called_once()
