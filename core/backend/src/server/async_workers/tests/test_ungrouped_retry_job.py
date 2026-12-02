"""
Unit tests for server/async_workers/ungrouped_retry_job.py.
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.async_workers import ungrouped_retry_job
from src.server.models.api.enums import Status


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
        result = await ungrouped_retry_job.retry_ungrouped_alerts_async()

    assert result is None


@pytest.mark.asyncio
async def test_returns_when_no_ungrouped_alerts():
    session = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=result)

    config = MagicMock(
        ungrouped_alerts_lookback_hours=24,
        max_alerts_per_batch=50,
        standalone_alert_timeout_minutes=30,
    )

    with patch(
        "src.server.utilities.config.is_alert_grouping_enabled",
        new=AsyncMock(return_value=True),
    ), patch(
        "src.server.utilities.grouping_config.get_grouping_config_async",
        new=AsyncMock(return_value=config),
    ), patch.object(
        ungrouped_retry_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ):
        await ungrouped_retry_job.retry_ungrouped_alerts_async()


@pytest.mark.asyncio
async def test_separates_recent_and_standalone_alerts():
    now = datetime.now(timezone.utc)
    recent_alert = MagicMock(id=1, created_at=now)
    old_alert = MagicMock(id=2, created_at=now - timedelta(hours=2))

    session = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [recent_alert, old_alert]
    session.execute = AsyncMock(return_value=result)

    config = MagicMock(
        ungrouped_alerts_lookback_hours=24,
        max_alerts_per_batch=50,
        standalone_alert_timeout_minutes=30,
    )

    with patch(
        "src.server.utilities.config.is_alert_grouping_enabled",
        new=AsyncMock(return_value=True),
    ), patch(
        "src.server.utilities.grouping_config.get_grouping_config_async",
        new=AsyncMock(return_value=config),
    ), patch.object(
        ungrouped_retry_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        ungrouped_retry_job,
        "process_batch_alerts_for_grouping_async",
        new=AsyncMock(return_value={"ok": True}),
    ) as mock_process, patch.object(
        ungrouped_retry_job, "process_standalone_alerts", new=AsyncMock()
    ) as mock_standalone:
        await ungrouped_retry_job.retry_ungrouped_alerts_async()

    mock_process.assert_awaited_once_with([1])
    mock_standalone.assert_awaited_once()
    assert mock_standalone.call_args[0][1] == [old_alert]


@pytest.mark.asyncio
async def test_retry_ungrouped_alerts_raises_on_exception():
    with patch(
        "src.server.utilities.config.is_alert_grouping_enabled",
        new=AsyncMock(side_effect=RuntimeError("config error")),
    ):
        with pytest.raises(RuntimeError, match="config error"):
            await ungrouped_retry_job.retry_ungrouped_alerts_async()


@pytest.mark.asyncio
async def test_process_standalone_alerts_skips_when_triage_in_progress():
    session = MagicMock()

    in_progress_group_result = MagicMock()
    in_progress_group_result.scalars.return_value.all.return_value = [MagicMock(id=1)]
    in_progress_triage_result = MagicMock()
    in_progress_triage_result.scalars.return_value.all.return_value = []

    session.execute = AsyncMock(
        side_effect=[in_progress_group_result, in_progress_triage_result]
    )

    alert = MagicMock(id=5)

    await ungrouped_retry_job.process_standalone_alerts(session, [alert], MagicMock())

    # Should not proceed to create a triage record
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_process_standalone_alerts_returns_when_empty():
    session = MagicMock()

    empty_result = MagicMock()
    empty_result.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=empty_result)

    await ungrouped_retry_job.process_standalone_alerts(session, [], MagicMock())

    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_process_standalone_alerts_enqueues_triage():
    session = MagicMock()

    no_in_progress = MagicMock()
    no_in_progress.scalars.return_value.all.return_value = []
    no_latest_triage = MagicMock()
    no_latest_triage.scalar = None
    no_existing_eval = MagicMock()

    session.execute = AsyncMock(
        side_effect=[no_in_progress, no_in_progress]
    )
    session.scalar = AsyncMock(side_effect=[None, None])
    session.add = MagicMock()
    session.commit = AsyncMock()

    alert = MagicMock(id=7)

    with patch("src.triage.triage_job.enqueue_triage_job", return_value="job-123") as mock_enqueue:
        await ungrouped_retry_job.process_standalone_alerts(
            session, [alert], MagicMock()
        )

    mock_enqueue.assert_called_once()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_process_standalone_alerts_rolls_back_on_enqueue_failure():
    session = MagicMock()

    no_in_progress = MagicMock()
    no_in_progress.scalars.return_value.all.return_value = []

    session.execute = AsyncMock(side_effect=[no_in_progress, no_in_progress])
    session.scalar = AsyncMock(side_effect=[None, None])
    session.add = MagicMock()
    session.rollback = AsyncMock()

    alert = MagicMock(id=9)

    with patch(
        "src.triage.triage_job.enqueue_triage_job",
        side_effect=RuntimeError("enqueue failed"),
    ):
        await ungrouped_retry_job.process_standalone_alerts(
            session, [alert], MagicMock()
        )

    session.rollback.assert_awaited_once()


def test_run_ungrouped_retry_worker_reraises_on_failure():
    def _fail(coro):
        coro.close()
        raise RuntimeError("fail")

    with patch("asyncio.run", side_effect=_fail):
        with pytest.raises(RuntimeError, match="fail"):
            ungrouped_retry_job.run_ungrouped_retry_worker()


def test_run_ungrouped_retry_worker_success():
    def _succeed(coro):
        coro.close()

    with patch("asyncio.run", side_effect=_succeed) as mock_run:
        ungrouped_retry_job.run_ungrouped_retry_worker()

    mock_run.assert_called_once()
