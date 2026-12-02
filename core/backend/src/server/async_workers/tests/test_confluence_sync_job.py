"""
Unit tests for server/async_workers/confluence_sync_job.py.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.async_workers import confluence_sync_job


class AsyncSessionCtx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


def test_is_confluence_configured_false_when_no_config():
    assert confluence_sync_job._is_confluence_configured(None) is False


def test_is_confluence_configured_false_when_missing_external_runbook_config():
    app_config = MagicMock(external_runbook_config=None)
    assert confluence_sync_job._is_confluence_configured(app_config) is False


def test_is_confluence_configured_true_when_enabled():
    app_config = MagicMock(
        external_runbook_config={"confluence": {"enabled": True}}
    )
    assert confluence_sync_job._is_confluence_configured(app_config) is True


def test_is_confluence_configured_false_when_disabled():
    app_config = MagicMock(
        external_runbook_config={"confluence": {"enabled": False}}
    )
    assert confluence_sync_job._is_confluence_configured(app_config) is False


def test_extract_confluence_credentials_returns_none_when_incomplete():
    config = {"base_url": "https://x.atlassian.net", "username": "", "api_token": "tok"}
    assert confluence_sync_job._extract_confluence_credentials(config) is None


def test_extract_confluence_credentials_returns_config_when_complete():
    config = {
        "base_url": "https://x.atlassian.net/",
        "username": "user",
        "api_token": "tok",
    }
    result = confluence_sync_job._extract_confluence_credentials(config)
    assert result["base_url"] == "https://x.atlassian.net"
    assert result["username"] == "user"
    assert result["api_token"] == "tok"


def test_should_update_runbook_false_when_version_matches():
    runbook = MagicMock(source_metadata={"version": 3}, title="rb")
    assert confluence_sync_job._should_update_runbook(runbook, 3) is False


def test_should_update_runbook_true_when_version_differs():
    runbook = MagicMock(source_metadata={"version": 2}, title="rb")
    assert confluence_sync_job._should_update_runbook(runbook, 3) is True


def test_normalize_embedding_handles_string():
    result = confluence_sync_job._normalize_embedding("[1.0, 2.0, 3.0]")
    assert result == [1.0, 2.0, 3.0]


def test_normalize_embedding_handles_list():
    result = confluence_sync_job._normalize_embedding([1.0, 2.0])
    assert result == [1.0, 2.0]


def test_init_sync_stats_defaults():
    stats = confluence_sync_job._init_sync_stats()
    assert stats == {
        "checked": 0,
        "updated": 0,
        "unchanged": 0,
        "errors": 0,
        "skipped_no_config": 0,
    }


def test_update_stats_increments_updated():
    stats = confluence_sync_job._init_sync_stats()
    confluence_sync_job._update_stats(stats, True)
    assert stats["updated"] == 1


def test_update_stats_increments_unchanged():
    stats = confluence_sync_job._init_sync_stats()
    confluence_sync_job._update_stats(stats, False)
    assert stats["unchanged"] == 1


def test_update_stats_increments_errors_when_none():
    stats = confluence_sync_job._init_sync_stats()
    confluence_sync_job._update_stats(stats, None)
    assert stats["errors"] == 1


def test_should_commit_batch_true_at_threshold():
    stats = {"updated": 10}
    assert confluence_sync_job._should_commit_batch(stats) is True


def test_should_commit_batch_false_below_threshold():
    stats = {"updated": 3}
    assert confluence_sync_job._should_commit_batch(stats) is False


@pytest.mark.asyncio
async def test_get_confluence_config_for_sync_returns_none_when_not_configured():
    session = MagicMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    session.execute = AsyncMock(return_value=result)

    with patch.object(
        confluence_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ):
        config = await confluence_sync_job._get_confluence_config_for_sync()

    assert config is None


@pytest.mark.asyncio
async def test_get_confluence_config_for_sync_returns_none_when_incomplete():
    app_config = MagicMock(
        external_runbook_config={
            "confluence": {"enabled": True, "base_url": "", "username": "", "api_token": ""}
        }
    )
    session = MagicMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = app_config
    session.execute = AsyncMock(return_value=result)

    with patch.object(
        confluence_sync_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ):
        config = await confluence_sync_job._get_confluence_config_for_sync()

    assert config is None


@pytest.mark.asyncio
async def test_sync_confluence_runbooks_skips_when_not_configured():
    with patch.object(
        confluence_sync_job,
        "_get_confluence_config_for_sync",
        new=AsyncMock(return_value=None),
    ):
        stats = await confluence_sync_job.sync_confluence_runbooks()

    assert stats["skipped_no_config"] == 1


@pytest.mark.asyncio
async def test_sync_confluence_runbooks_handles_exception_gracefully():
    with patch.object(
        confluence_sync_job,
        "_get_confluence_config_for_sync",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        stats = await confluence_sync_job.sync_confluence_runbooks()

    # Exception is swallowed; stats dict is still returned
    assert stats["checked"] == 0


def test_execute_confluence_sync_job_reraises_on_failure():
    def _fail(coro):
        coro.close()
        raise RuntimeError("fail")

    with patch.object(confluence_sync_job, "get_current_job", return_value=None), \
         patch("asyncio.run", side_effect=_fail):
        with pytest.raises(RuntimeError, match="fail"):
            confluence_sync_job.execute_confluence_sync_job()


def test_execute_confluence_sync_job_returns_stats_on_success():
    def _succeed(coro):
        coro.close()
        return {"checked": 1}

    with patch.object(confluence_sync_job, "get_current_job", return_value=None), \
         patch("asyncio.run", side_effect=_succeed):
        stats = confluence_sync_job.execute_confluence_sync_job()

    assert stats == {"checked": 1}


def test_remove_existing_sync_jobs_cancels_matching_jobs():
    matching_job = MagicMock(
        func_name="src.server.async_workers.confluence_sync_job.execute_confluence_sync_job"
    )
    other_job = MagicMock(func_name="some.other.job")
    scheduler = MagicMock()
    scheduler.get_jobs.return_value = [matching_job, other_job]

    confluence_sync_job._remove_existing_sync_jobs(scheduler)

    scheduler.cancel.assert_called_once_with(matching_job)


def test_schedule_daily_confluence_sync_registers_job():
    scheduler = MagicMock()
    scheduler.get_jobs.return_value = []
    scheduler.cron.return_value = MagicMock(id="job-1")

    with patch.object(confluence_sync_job, "get_scheduler", return_value=scheduler):
        job_id = confluence_sync_job.schedule_daily_confluence_sync()

    assert job_id == "job-1"
    scheduler.cron.assert_called_once()


def test_schedule_daily_confluence_sync_reraises_on_failure():
    with patch.object(
        confluence_sync_job, "get_scheduler", side_effect=RuntimeError("fail")
    ):
        with pytest.raises(RuntimeError, match="fail"):
            confluence_sync_job.schedule_daily_confluence_sync()


def test_enqueue_confluence_sync_now_returns_job_id():
    mock_job = MagicMock(id="job-2")
    mock_queue = MagicMock()
    mock_queue.enqueue.return_value = mock_job

    with patch.object(confluence_sync_job, "get_queue", return_value=mock_queue):
        job_id = confluence_sync_job.enqueue_confluence_sync_now()

    assert job_id == "job-2"
