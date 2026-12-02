"""
Unit tests for triage_evaluation/group_evaluation_job.py.

All DB sessions, schedulers/queues, and metric classes are mocked so these
tests run fully offline and deterministically.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Must be imported before src.triage_evaluation to avoid a circular import
# (src.triage.triage_job imports from src.triage_evaluation at module load time).
import src.triage  # noqa: F401

from src.server.models.api.enums import Status
from src.triage_evaluation import group_evaluation_job


class AsyncSessionCtx:
    """Minimal async context manager wrapping a mock session."""

    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


def make_session(scalar_results):
    session = MagicMock()
    session.scalar = AsyncMock(side_effect=scalar_results)
    session.commit = AsyncMock()
    return session


@pytest.mark.asyncio
async def test_raises_when_group_not_found():
    session = make_session([None])
    with patch.object(group_evaluation_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        with pytest.raises(ValueError, match="Alert group 1 not found"):
            await group_evaluation_job._execute_group_evaluation_job_async(1)


@pytest.mark.asyncio
async def test_raises_when_eval_record_not_found():
    group = MagicMock()
    session = make_session([group, None])
    with patch.object(group_evaluation_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        with pytest.raises(ValueError, match="Evaluation record for group 1 not found"):
            await group_evaluation_job._execute_group_evaluation_job_async(1)


@pytest.mark.asyncio
async def test_requeues_when_triage_in_progress():
    group = MagicMock(triage_status="in_progress")
    eval_record = MagicMock()
    session = make_session([group, eval_record])

    mock_scheduler = MagicMock()
    mock_scheduler.enqueue_in.return_value = MagicMock(id="job-789")

    with patch.object(group_evaluation_job, "async_db_session", return_value=AsyncSessionCtx(session)), \
         patch.object(group_evaluation_job, "get_scheduler", return_value=mock_scheduler):
        await group_evaluation_job._execute_group_evaluation_job_async(1)

    assert eval_record.job_id == "job-789"
    mock_scheduler.enqueue_in.assert_called_once()


@pytest.mark.asyncio
async def test_sets_error_when_triage_failed():
    group = MagicMock(triage_status="failed")
    eval_record = MagicMock()
    session = make_session([group, eval_record])

    with patch.object(group_evaluation_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        await group_evaluation_job._execute_group_evaluation_job_async(1)

    assert eval_record.status == Status.ERROR
    assert eval_record.error_message == "Triage failed, evaluation skipped"


@pytest.mark.asyncio
async def test_success_path_sets_success_status_and_scores():
    group = MagicMock(triage_status="completed", alerts=[], group_name="g1", severity=None)
    eval_record = MagicMock()
    session = make_session([group, eval_record])

    mock_model = MagicMock()
    mock_model._initialize_model = AsyncMock()
    mock_model.llm_metrics_tracker.get_stats.return_value = {"total_tokens": 5, "total_cost": 0.1}

    metrics = {
        "orchestrator_coordination": {"score": 80, "reason": "good"},
        "orchestrator_task_completion": {"score": 90, "reason": "great"},
        "sub_agent_tool_utilization": {"score": 70, "reason": "ok"},
        "sub_agent_task_completion": {"score": 85, "reason": "nice"},
    }

    with patch.object(group_evaluation_job, "async_db_session", return_value=AsyncSessionCtx(session)), \
         patch.object(group_evaluation_job, "is_chaos_system_enabled", new=AsyncMock(return_value=False)), \
         patch.object(group_evaluation_job, "LangGraphLLMWrapper", return_value=mock_model), \
         patch.object(group_evaluation_job, "measure_group_metrics", new=AsyncMock(return_value=metrics)), \
         patch("src.triage_evaluation.evaluation_job.generate_evaluation_summary", new=AsyncMock(return_value="Summary")):
        await group_evaluation_job._execute_group_evaluation_job_async(1)

    assert eval_record.status == Status.SUCCESS
    assert eval_record.orch_agent_util_score_percent == 80
    assert eval_record.reason == "Summary"
    assert eval_record.tokens_used == 5


@pytest.mark.asyncio
async def test_sets_error_and_reraises_when_metrics_evaluation_fails():
    group = MagicMock(triage_status="completed", alerts=[], group_name="g1", severity=None)
    eval_record = MagicMock()
    session = make_session([group, eval_record])

    mock_model = MagicMock()
    mock_model._initialize_model = AsyncMock()

    with patch.object(group_evaluation_job, "async_db_session", return_value=AsyncSessionCtx(session)), \
         patch.object(group_evaluation_job, "is_chaos_system_enabled", new=AsyncMock(return_value=False)), \
         patch.object(group_evaluation_job, "LangGraphLLMWrapper", return_value=mock_model), \
         patch.object(group_evaluation_job, "measure_group_metrics", new=AsyncMock(side_effect=RuntimeError("boom"))):
        with pytest.raises(RuntimeError, match="boom"):
            await group_evaluation_job._execute_group_evaluation_job_async(1)

    assert eval_record.status == Status.ERROR
    assert eval_record.error_message == "boom"


def test_execute_group_evaluation_job_reraises_on_failure():
    def _fail(coro):
        coro.close()  # avoid "coroutine was never awaited" warning
        raise RuntimeError("fail")

    mock_job = MagicMock(id="job-1")
    with patch.object(group_evaluation_job, "get_current_job", return_value=mock_job), \
         patch("asyncio.run", side_effect=_fail):
        with pytest.raises(RuntimeError, match="fail"):
            group_evaluation_job.execute_group_evaluation_job(1)


def test_enqueue_group_evaluation_job_returns_job_id():
    mock_job = MagicMock(id="job-999")
    mock_queue = MagicMock()
    mock_queue.enqueue.return_value = mock_job

    with patch.object(group_evaluation_job, "get_queue", return_value=mock_queue):
        job_id = group_evaluation_job.enqueue_group_evaluation_job(1)

    assert job_id == "job-999"
    mock_queue.enqueue.assert_called_once()


def test_enqueue_group_evaluation_job_reraises_on_failure():
    with patch.object(group_evaluation_job, "get_queue", side_effect=RuntimeError("redis down")):
        with pytest.raises(RuntimeError, match="redis down"):
            group_evaluation_job.enqueue_group_evaluation_job(1)
