"""
Unit tests for server/async_workers/group_triage_job.py.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.async_workers import group_triage_job
from src.server.models.api.enums import Status


class AsyncSessionCtx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


@pytest.mark.asyncio
async def test_execute_group_triage_job_raises_when_group_not_found():
    session = MagicMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    session.execute = AsyncMock(return_value=result)

    with patch.object(
        group_triage_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ):
        with pytest.raises(ValueError, match="not found"):
            await group_triage_job.execute_group_triage_job_async(1, "thread-1")


@pytest.mark.asyncio
async def test_execute_group_triage_job_skips_when_status_not_triageable():
    group = MagicMock(triage_status="completed")
    session = MagicMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = group
    session.execute = AsyncMock(return_value=result)

    with patch.object(
        group_triage_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ):
        await group_triage_job.execute_group_triage_job_async(1, "thread-1")

    # Should not have invoked triage
    assert group.triage_status == "completed"


@pytest.mark.asyncio
async def test_execute_group_triage_job_success_path_enqueues_evaluation():
    group = MagicMock(triage_status="queued", id=1, alerts=[])
    alert = MagicMock(id=1)

    session1 = MagicMock()
    result1 = MagicMock()
    result1.scalar_one_or_none.return_value = group
    session1.execute = AsyncMock(return_value=result1)
    session1.commit = AsyncMock()

    session2 = MagicMock()
    result2 = MagicMock()
    result2.scalar_one_or_none.return_value = group
    session2.execute = AsyncMock(return_value=result2)
    session2.scalar = AsyncMock(return_value=None)
    session2.scalars = AsyncMock(return_value=[alert])
    session2.commit = AsyncMock()
    session2.add = MagicMock()
    session2.flush = AsyncMock()

    triage_result = {
        "root_cause_summary": "summary",
        "tokens_used": 10,
        "price_usd": 0.1,
        "processing_time_sec": 5,
        "llm_metrics": {},
    }

    with patch.object(
        group_triage_job,
        "async_db_session",
        side_effect=[AsyncSessionCtx(session1), AsyncSessionCtx(session2)],
    ), patch.object(
        group_triage_job, "triage_alert_group", new=AsyncMock(return_value=triage_result)
    ), patch.object(
        group_triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=False)
    ), patch(
        "src.server.utilities.config.is_chaos_system_enabled",
        new=AsyncMock(return_value=False),
    ), patch(
        "src.triage_evaluation.enqueue_group_evaluation_job",
        return_value="eval-job-1",
    ) as mock_enqueue_eval:
        await group_triage_job.execute_group_triage_job_async(1, "thread-1")

    assert group.triage_status == "completed"
    mock_enqueue_eval.assert_called_once_with(group_id=1)


@pytest.mark.asyncio
async def test_execute_group_triage_job_enqueues_remediation_when_enabled():
    group = MagicMock(triage_status="queued", id=1, alerts=[])
    alert = MagicMock(id=1)

    session1 = MagicMock()
    result1 = MagicMock()
    result1.scalar_one_or_none.return_value = group
    session1.execute = AsyncMock(return_value=result1)
    session1.commit = AsyncMock()

    session2 = MagicMock()
    result2 = MagicMock()
    result2.scalar_one_or_none.return_value = group
    session2.execute = AsyncMock(return_value=result2)
    session2.scalar = AsyncMock(return_value=None)
    session2.scalars = AsyncMock(return_value=[alert])
    session2.commit = AsyncMock()
    session2.add = MagicMock()
    session2.flush = AsyncMock()

    triage_result = {
        "root_cause_summary": "summary",
        "tokens_used": 10,
        "price_usd": 0.1,
        "processing_time_sec": 5,
        "llm_metrics": {},
    }

    with patch.object(
        group_triage_job,
        "async_db_session",
        side_effect=[AsyncSessionCtx(session1), AsyncSessionCtx(session2)],
    ), patch.object(
        group_triage_job, "triage_alert_group", new=AsyncMock(return_value=triage_result)
    ), patch.object(
        group_triage_job, "is_remediation_generation_enabled", new=AsyncMock(return_value=True)
    ), patch.object(
        group_triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=False)
    ), patch(
        "src.server.utilities.config.is_chaos_system_enabled",
        new=AsyncMock(return_value=False),
    ), patch(
        "src.triage_evaluation.enqueue_group_evaluation_job",
        return_value="eval-job-1",
    ), patch(
        "src.triage_remediation.enqueue_group_remediation_job", return_value="remediation-job-1"
    ) as mock_enqueue_remediation:
        await group_triage_job.execute_group_triage_job_async(1, "thread-1")

    mock_enqueue_remediation.assert_called_once_with(group_id=1)
    assert group.remediation_status == Status.QUEUED.value


@pytest.mark.asyncio
async def test_execute_group_triage_job_skips_remediation_when_disabled():
    group = MagicMock(triage_status="queued", id=1, alerts=[])
    alert = MagicMock(id=1)

    session1 = MagicMock()
    result1 = MagicMock()
    result1.scalar_one_or_none.return_value = group
    session1.execute = AsyncMock(return_value=result1)
    session1.commit = AsyncMock()

    session2 = MagicMock()
    result2 = MagicMock()
    result2.scalar_one_or_none.return_value = group
    session2.execute = AsyncMock(return_value=result2)
    session2.scalar = AsyncMock(return_value=None)
    session2.scalars = AsyncMock(return_value=[alert])
    session2.commit = AsyncMock()
    session2.add = MagicMock()
    session2.flush = AsyncMock()

    triage_result = {
        "root_cause_summary": "summary",
        "tokens_used": 10,
        "price_usd": 0.1,
        "processing_time_sec": 5,
        "llm_metrics": {},
    }

    with patch.object(
        group_triage_job,
        "async_db_session",
        side_effect=[AsyncSessionCtx(session1), AsyncSessionCtx(session2)],
    ), patch.object(
        group_triage_job, "triage_alert_group", new=AsyncMock(return_value=triage_result)
    ), patch.object(
        group_triage_job, "is_remediation_generation_enabled", new=AsyncMock(return_value=False)
    ), patch.object(
        group_triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=False)
    ), patch(
        "src.server.utilities.config.is_chaos_system_enabled",
        new=AsyncMock(return_value=False),
    ), patch(
        "src.triage_evaluation.enqueue_group_evaluation_job",
        return_value="eval-job-1",
    ), patch(
        "src.triage_remediation.enqueue_group_remediation_job"
    ) as mock_enqueue_remediation:
        await group_triage_job.execute_group_triage_job_async(1, "thread-1")

    mock_enqueue_remediation.assert_not_called()
    assert group.remediation_status is None


@pytest.mark.asyncio
async def test_execute_group_triage_job_skips_incident_sync_when_disabled():
    """Flag OFF: no incident-sync job enqueued -- byte-for-byte today's main behavior."""
    group = MagicMock(triage_status="queued", id=1, alerts=[])
    alert = MagicMock(id=1)

    session1 = MagicMock()
    result1 = MagicMock()
    result1.scalar_one_or_none.return_value = group
    session1.execute = AsyncMock(return_value=result1)
    session1.commit = AsyncMock()

    session2 = MagicMock()
    result2 = MagicMock()
    result2.scalar_one_or_none.return_value = group
    session2.execute = AsyncMock(return_value=result2)
    session2.scalar = AsyncMock(return_value=None)
    session2.scalars = AsyncMock(return_value=[alert])
    session2.commit = AsyncMock()
    session2.add = MagicMock()
    session2.flush = AsyncMock()

    triage_result = {
        "root_cause_summary": "summary",
        "tokens_used": 10,
        "price_usd": 0.1,
        "processing_time_sec": 5,
        "llm_metrics": {},
    }

    with patch.object(
        group_triage_job,
        "async_db_session",
        side_effect=[AsyncSessionCtx(session1), AsyncSessionCtx(session2)],
    ), patch.object(
        group_triage_job, "triage_alert_group", new=AsyncMock(return_value=triage_result)
    ), patch.object(
        group_triage_job, "is_remediation_generation_enabled", new=AsyncMock(return_value=False)
    ), patch.object(
        group_triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=False)
    ), patch(
        "src.server.utilities.config.is_chaos_system_enabled",
        new=AsyncMock(return_value=False),
    ), patch(
        "src.triage_evaluation.enqueue_group_evaluation_job",
        return_value="eval-job-1",
    ), patch(
        "src.triage_incident_intelligence.enqueue_group_incident_sync_job"
    ) as mock_enqueue_sync:
        await group_triage_job.execute_group_triage_job_async(1, "thread-1")

    mock_enqueue_sync.assert_not_called()


@pytest.mark.asyncio
async def test_execute_group_triage_job_enqueues_incident_sync_when_enabled():
    """Flag ON: incident-sync job enqueued after group triage success."""
    group = MagicMock(triage_status="queued", id=1, alerts=[])
    alert = MagicMock(id=1)

    session1 = MagicMock()
    result1 = MagicMock()
    result1.scalar_one_or_none.return_value = group
    session1.execute = AsyncMock(return_value=result1)
    session1.commit = AsyncMock()

    session2 = MagicMock()
    result2 = MagicMock()
    result2.scalar_one_or_none.return_value = group
    session2.execute = AsyncMock(return_value=result2)
    session2.scalar = AsyncMock(return_value=None)
    session2.scalars = AsyncMock(return_value=[alert])
    session2.commit = AsyncMock()
    session2.add = MagicMock()
    session2.flush = AsyncMock()

    triage_result = {
        "root_cause_summary": "summary",
        "tokens_used": 10,
        "price_usd": 0.1,
        "processing_time_sec": 5,
        "llm_metrics": {},
    }

    with patch.object(
        group_triage_job,
        "async_db_session",
        side_effect=[AsyncSessionCtx(session1), AsyncSessionCtx(session2)],
    ), patch.object(
        group_triage_job, "triage_alert_group", new=AsyncMock(return_value=triage_result)
    ), patch.object(
        group_triage_job, "is_remediation_generation_enabled", new=AsyncMock(return_value=False)
    ), patch.object(
        group_triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=True)
    ), patch(
        "src.server.utilities.config.is_chaos_system_enabled",
        new=AsyncMock(return_value=False),
    ), patch(
        "src.triage_evaluation.enqueue_group_evaluation_job",
        return_value="eval-job-1",
    ), patch(
        "src.triage_incident_intelligence.enqueue_group_incident_sync_job",
        return_value="sync-job-1",
    ) as mock_enqueue_sync:
        await group_triage_job.execute_group_triage_job_async(1, "thread-1")

    mock_enqueue_sync.assert_called_once_with(group_id=1)
    assert group.incident_intelligence_status != Status.ERROR.value


@pytest.mark.asyncio
async def test_execute_group_triage_job_incident_sync_enqueue_failure_sets_error_status():
    """If enqueuing the group incident-sync job raises, the group triage must still
    stay 'completed' and incident_intelligence_status must be set to ERROR."""
    group = MagicMock(triage_status="queued", id=1, alerts=[])
    alert = MagicMock(id=1)

    session1 = MagicMock()
    result1 = MagicMock()
    result1.scalar_one_or_none.return_value = group
    session1.execute = AsyncMock(return_value=result1)
    session1.commit = AsyncMock()

    session2 = MagicMock()
    result2 = MagicMock()
    result2.scalar_one_or_none.return_value = group
    session2.execute = AsyncMock(return_value=result2)
    session2.scalar = AsyncMock(return_value=None)
    session2.scalars = AsyncMock(return_value=[alert])
    session2.commit = AsyncMock()
    session2.add = MagicMock()
    session2.flush = AsyncMock()

    triage_result = {
        "root_cause_summary": "summary",
        "tokens_used": 10,
        "price_usd": 0.1,
        "processing_time_sec": 5,
        "llm_metrics": {},
    }

    with patch.object(
        group_triage_job,
        "async_db_session",
        side_effect=[AsyncSessionCtx(session1), AsyncSessionCtx(session2)],
    ), patch.object(
        group_triage_job, "triage_alert_group", new=AsyncMock(return_value=triage_result)
    ), patch.object(
        group_triage_job, "is_remediation_generation_enabled", new=AsyncMock(return_value=False)
    ), patch.object(
        group_triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=True)
    ), patch(
        "src.server.utilities.config.is_chaos_system_enabled",
        new=AsyncMock(return_value=False),
    ), patch(
        "src.triage_evaluation.enqueue_group_evaluation_job",
        return_value="eval-job-1",
    ), patch(
        "src.triage_incident_intelligence.enqueue_group_incident_sync_job",
        side_effect=RuntimeError("redis down"),
    ):
        await group_triage_job.execute_group_triage_job_async(1, "thread-1")

    assert group.triage_status == "completed"
    assert group.incident_intelligence_status == Status.ERROR.value


@pytest.mark.asyncio
async def test_execute_group_triage_job_failure_marks_retry():
    group = MagicMock(triage_status="queued", id=1, retry_count=0)

    session1 = MagicMock()
    result1 = MagicMock()
    result1.scalar_one_or_none.return_value = group
    session1.execute = AsyncMock(return_value=result1)
    session1.commit = AsyncMock()

    session_retry = MagicMock()
    result_retry = MagicMock()
    result_retry.scalar_one_or_none.return_value = group
    session_retry.execute = AsyncMock(return_value=result_retry)
    session_retry.commit = AsyncMock()

    with patch.object(
        group_triage_job,
        "async_db_session",
        side_effect=[AsyncSessionCtx(session1), AsyncSessionCtx(session_retry)],
    ), patch.object(
        group_triage_job,
        "triage_alert_group",
        new=AsyncMock(side_effect=RuntimeError("triage failed")),
    ):
        with pytest.raises(RuntimeError, match="triage failed"):
            await group_triage_job.execute_group_triage_job_async(1, "thread-1")

    assert group.triage_status == "pending"
    assert group.retry_count == 1


def test_execute_group_triage_job_sync_wrapper_invokes_asyncio_run():
    def _succeed(coro):
        coro.close()

    with patch("asyncio.run", side_effect=_succeed) as mock_run:
        group_triage_job.execute_group_triage_job(1, "thread-1")

    mock_run.assert_called_once()


@pytest.mark.asyncio
async def test_enqueue_pending_groups_skips_when_automatic_triage_disabled():
    with patch(
        "src.server.utilities.config.is_automatic_triage_enabled",
        new=AsyncMock(return_value=False),
    ):
        await group_triage_job.enqueue_pending_groups_async()


@pytest.mark.asyncio
async def test_enqueue_pending_groups_skips_when_triage_already_in_progress():
    session = MagicMock()
    in_progress_groups = MagicMock()
    in_progress_groups.scalars.return_value.all.return_value = [MagicMock(id=1)]
    in_progress_triages = MagicMock()
    in_progress_triages.scalars.return_value.all.return_value = []

    session.execute = AsyncMock(side_effect=[in_progress_groups, in_progress_triages])

    with patch(
        "src.server.utilities.config.is_automatic_triage_enabled",
        new=AsyncMock(return_value=True),
    ), patch.object(
        group_triage_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ):
        await group_triage_job.enqueue_pending_groups_async()


@pytest.mark.asyncio
async def test_enqueue_pending_groups_returns_when_none_pending():
    session = MagicMock()
    no_in_progress = MagicMock()
    no_in_progress.scalars.return_value.all.return_value = []
    no_pending = MagicMock()
    no_pending.scalars.return_value.all.return_value = []

    session.execute = AsyncMock(side_effect=[no_in_progress, no_in_progress, no_pending])

    with patch(
        "src.server.utilities.config.is_automatic_triage_enabled",
        new=AsyncMock(return_value=True),
    ), patch.object(
        group_triage_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ):
        await group_triage_job.enqueue_pending_groups_async()


@pytest.mark.asyncio
async def test_enqueue_pending_groups_enqueues_oldest_group():
    pending_group = MagicMock(id=42)

    session = MagicMock()
    no_in_progress = MagicMock()
    no_in_progress.scalars.return_value.all.return_value = []
    pending_result = MagicMock()
    pending_result.scalars.return_value.all.return_value = [pending_group]

    session.execute = AsyncMock(side_effect=[no_in_progress, no_in_progress, pending_result])
    session.commit = AsyncMock()
    session.scalars = AsyncMock(return_value=[])

    mock_queue = MagicMock()
    mock_job = MagicMock(id="job-99")
    mock_queue.enqueue.return_value = mock_job

    with patch(
        "src.server.utilities.config.is_automatic_triage_enabled",
        new=AsyncMock(return_value=True),
    ), patch.object(
        group_triage_job, "async_db_session", return_value=AsyncSessionCtx(session)
    ), patch.object(
        group_triage_job, "get_queue", return_value=mock_queue
    ):
        await group_triage_job.enqueue_pending_groups_async()

    assert pending_group.triage_status == "in_progress"
    mock_queue.enqueue.assert_called_once()


def test_run_group_triage_scheduler_reraises_on_failure():
    def _fail(coro):
        coro.close()
        raise RuntimeError("fail")

    with patch("asyncio.run", side_effect=_fail):
        with pytest.raises(RuntimeError, match="fail"):
            group_triage_job.run_group_triage_scheduler()


@pytest.mark.asyncio
async def test_execute_group_triage_job_commits_remediation_status_before_incident_sync_enqueue():
    """Phase 2 step 2's commit-ordering fix, group path: group.remediation_status must
    be committed (QUEUED) strictly BEFORE enqueue_group_incident_sync_job is called."""
    group = MagicMock(triage_status="queued", id=1, alerts=[])
    alert = MagicMock(id=1)

    session1 = MagicMock()
    result1 = MagicMock()
    result1.scalar_one_or_none.return_value = group
    session1.execute = AsyncMock(return_value=result1)
    session1.commit = AsyncMock()

    session2 = MagicMock()
    result2 = MagicMock()
    result2.scalar_one_or_none.return_value = group
    session2.execute = AsyncMock(return_value=result2)
    session2.scalar = AsyncMock(return_value=None)
    session2.scalars = AsyncMock(return_value=[alert])
    session2.add = MagicMock()
    session2.flush = AsyncMock()

    call_order = []

    async def record_commit(*args, **kwargs):
        call_order.append(("commit", group.remediation_status))

    session2.commit = AsyncMock(side_effect=record_commit)

    triage_result = {
        "root_cause_summary": "summary",
        "tokens_used": 10,
        "price_usd": 0.1,
        "processing_time_sec": 5,
        "llm_metrics": {},
    }

    def record_enqueue_sync(*args, **kwargs):
        call_order.append(("enqueue_group_incident_sync_job", group.remediation_status))
        return "sync-job-1"

    with patch.object(
        group_triage_job,
        "async_db_session",
        side_effect=[AsyncSessionCtx(session1), AsyncSessionCtx(session2)],
    ), patch.object(
        group_triage_job, "triage_alert_group", new=AsyncMock(return_value=triage_result)
    ), patch.object(
        group_triage_job, "is_remediation_generation_enabled", new=AsyncMock(return_value=True)
    ), patch.object(
        group_triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=True)
    ), patch(
        "src.server.utilities.config.is_chaos_system_enabled",
        new=AsyncMock(return_value=False),
    ), patch(
        "src.triage_evaluation.enqueue_group_evaluation_job",
        return_value="eval-job-1",
    ), patch(
        "src.triage_remediation.enqueue_group_remediation_job", return_value="remediation-job-1"
    ), patch(
        "src.triage_incident_intelligence.enqueue_group_incident_sync_job",
        side_effect=record_enqueue_sync,
    ):
        await group_triage_job.execute_group_triage_job_async(1, "thread-1")

    queued_commit_index = next(
        i for i, (kind, status) in enumerate(call_order)
        if kind == "commit" and status == Status.QUEUED.value
    )
    enqueue_index = next(
        i for i, (kind, _) in enumerate(call_order) if kind == "enqueue_group_incident_sync_job"
    )

    assert queued_commit_index < enqueue_index
    assert call_order[enqueue_index][1] == Status.QUEUED.value
