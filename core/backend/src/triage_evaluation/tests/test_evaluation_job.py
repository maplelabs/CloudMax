"""
Unit tests for triage_evaluation/evaluation_job.py.

All DB sessions, schedulers/queues, and metric classes are mocked so these
tests run fully offline and deterministically.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Must be imported before src.triage_evaluation to avoid a circular import
# (src.triage.triage_job imports from src.triage_evaluation at module load time).
import src.triage  # noqa: F401

from src.server.models.api.enums import Status
from src.triage_evaluation import evaluation_job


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
async def test_raises_when_alert_not_found():
    session = make_session([None])
    with patch.object(evaluation_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        with pytest.raises(ValueError, match="Alert 1 not found"):
            await evaluation_job.run_evaluation_analysis(1)


@pytest.mark.asyncio
async def test_raises_when_triage_not_found():
    alert = MagicMock()
    session = make_session([alert, None])
    with patch.object(evaluation_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        with pytest.raises(ValueError, match="Triage record for alert 1 not found"):
            await evaluation_job.run_evaluation_analysis(1)


@pytest.mark.asyncio
async def test_raises_when_eval_record_not_found():
    alert = MagicMock()
    triage = MagicMock(status=Status.SUCCESS)
    session = make_session([alert, triage, None])
    with patch.object(evaluation_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        with pytest.raises(ValueError, match="Evaluation record for alert 1 not found"):
            await evaluation_job.run_evaluation_analysis(1)


@pytest.mark.asyncio
async def test_requeues_when_triage_still_in_progress():
    alert = MagicMock()
    triage = MagicMock(status=Status.PROCESSING)
    eval_record = MagicMock()
    session = make_session([alert, triage, eval_record])

    mock_scheduler = MagicMock()
    mock_scheduler.enqueue_in.return_value = MagicMock(id="job-123")

    with patch.object(evaluation_job, "async_db_session", return_value=AsyncSessionCtx(session)), \
         patch.object(evaluation_job, "get_scheduler", return_value=mock_scheduler):
        await evaluation_job.run_evaluation_analysis(1)

    assert eval_record.job_id == "job-123"
    session.commit.assert_awaited()
    mock_scheduler.enqueue_in.assert_called_once()


@pytest.mark.asyncio
async def test_sets_error_when_triage_failed():
    alert = MagicMock()
    triage = MagicMock(status=Status.ERROR)
    eval_record = MagicMock()
    session = make_session([alert, triage, eval_record])

    with patch.object(evaluation_job, "async_db_session", return_value=AsyncSessionCtx(session)):
        await evaluation_job.run_evaluation_analysis(1)

    assert eval_record.status == Status.ERROR
    assert eval_record.error_message == "Triage failed, evaluation skipped"


@pytest.mark.asyncio
async def test_success_path_sets_success_status_and_scores():
    alert = MagicMock(fault_ledger=None)
    triage = MagicMock(status=Status.SUCCESS)
    eval_record = MagicMock()
    session = make_session([alert, triage, eval_record])

    mock_model = MagicMock()
    mock_model._initialize_model = AsyncMock()
    mock_model.usage_callback.usage_metadata = None
    mock_model.llm_metrics_tracker.get_stats.return_value = {"total_tokens": 10}

    metrics = {
        "orchestrator_coordination": {"score": 80, "reason": "good"},
        "orchestrator_task_completion": {"score": 90, "reason": "great"},
        "sub_agent_tool_utilization": {"score": 70, "reason": "ok"},
        "sub_agent_task_completion": {"score": 85, "reason": "nice"},
    }

    with patch.object(evaluation_job, "async_db_session", return_value=AsyncSessionCtx(session)), \
         patch.object(evaluation_job, "is_chaos_system_enabled", new=AsyncMock(return_value=False)), \
         patch.object(evaluation_job, "LangGraphLLMWrapper", return_value=mock_model), \
         patch.object(evaluation_job, "measure_all_metrics", new=AsyncMock(return_value=metrics)), \
         patch.object(evaluation_job, "generate_evaluation_summary", new=AsyncMock(return_value="Summary")), \
         patch.object(evaluation_job, "get_current_job", return_value=None), \
         patch.dict("os.environ", {"LANGFUSE_TRACING": "false"}, clear=False):
        await evaluation_job.run_evaluation_analysis(1)

    assert eval_record.status == Status.SUCCESS
    assert eval_record.orch_agent_util_score_percent == 80
    assert eval_record.reason == "Summary"


@pytest.mark.asyncio
async def test_sets_error_status_when_metrics_evaluation_fails():
    alert = MagicMock(fault_ledger=None)
    triage = MagicMock(status=Status.SUCCESS)
    eval_record = MagicMock()
    session = make_session([alert, triage, eval_record])

    mock_model = MagicMock()
    mock_model._initialize_model = AsyncMock()

    with patch.object(evaluation_job, "async_db_session", return_value=AsyncSessionCtx(session)), \
         patch.object(evaluation_job, "is_chaos_system_enabled", new=AsyncMock(return_value=False)), \
         patch.object(evaluation_job, "LangGraphLLMWrapper", return_value=mock_model), \
         patch.object(evaluation_job, "measure_all_metrics", new=AsyncMock(side_effect=RuntimeError("boom"))), \
         patch.object(evaluation_job, "get_current_job", return_value=None):
        await evaluation_job.run_evaluation_analysis(1)

    assert eval_record.status == Status.ERROR
    assert "boom" in eval_record.error_message


def test_execute_evaluation_job_swallows_exceptions():
    def _fail(coro):
        coro.close()  # avoid "coroutine was never awaited" warning
        raise RuntimeError("fail")

    with patch.object(evaluation_job, "get_current_job", return_value=None), \
         patch("asyncio.run", side_effect=_fail):
        # Should not raise - exception is caught and logged internally
        evaluation_job.execute_evaluation_job(1)


def test_enqueue_evaluation_job_returns_job_id():
    mock_job = MagicMock(id="job-456")
    mock_queue = MagicMock()
    mock_queue.enqueue.return_value = mock_job

    with patch.object(evaluation_job, "get_queue", return_value=mock_queue):
        job_id = evaluation_job.enqueue_evaluation_job(1)

    assert job_id == "job-456"
    mock_queue.enqueue.assert_called_once()


def test_enqueue_evaluation_job_reraises_on_failure():
    with patch.object(evaluation_job, "get_queue", side_effect=RuntimeError("redis down")):
        with pytest.raises(RuntimeError, match="redis down"):
            evaluation_job.enqueue_evaluation_job(1)
