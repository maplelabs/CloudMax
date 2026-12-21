"""
Unit tests for src/triage/triage_job.py's remediation-generation enqueue gate.

run_triage_analysis() is a large end-to-end function (DB session, the
orchestrator workflow, a Postgres checkpointer, usage/cost accounting), so
these tests mock every external dependency down to just exercising the
remediation-enqueue branch that runs after a triage is committed as SUCCESS,
mirroring the style used for the equivalent group_triage_job.py tests.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage

from src.server.models.api import Status
from src.triage import triage_job


class AsyncSessionCtx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


class FakeAstream:
    """Async generator yielding a single orchestrator chunk with final content."""

    def __aiter__(self):
        async def gen():
            analysis = AIMessage(content="This is the final root cause analysis summary.")
            yield ("orchestrator",), {"orchestrator": {"messages": [analysis]}}
        return gen()


def _build_common_mocks(session):
    """Return the patch objects shared by both enabled/disabled test cases."""
    compiled_orchestrator = MagicMock()
    compiled_orchestrator.astream = MagicMock(return_value=FakeAstream())

    orchestrator = MagicMock()
    orchestrator.compile = MagicMock(return_value=compiled_orchestrator)

    checkpointer_cm = MagicMock()
    checkpointer_cm.__aenter__ = AsyncMock(return_value=MagicMock(setup=AsyncMock()))
    checkpointer_cm.__aexit__ = AsyncMock(return_value=False)

    return orchestrator, checkpointer_cm


@pytest.mark.asyncio
async def test_run_triage_analysis_enqueues_remediation_when_enabled(monkeypatch):
    monkeypatch.setenv("POSTGRES_CHECKPOINTER_CONN_STRING", "postgresql://fake")

    alert = MagicMock(id=1, payload={"alert": "data"})
    triage_record = MagicMock(id=42, thread_id="thread-1")
    eval_record = MagicMock()

    session = MagicMock()
    session.scalar = AsyncMock(side_effect=[alert, triage_record, eval_record])
    session.execute = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))
    session.commit = AsyncMock()

    orchestrator, checkpointer_cm = _build_common_mocks(session)

    with patch.object(triage_job, "async_db_session", return_value=AsyncSessionCtx(session)), \
         patch.object(triage_job.OrchestratorWorkflow, "build", new=AsyncMock(return_value=orchestrator)), \
         patch.object(triage_job, "AsyncPostgresSaver") as mock_saver_cls, \
         patch.object(triage_job, "is_chaos_system_enabled", new=AsyncMock(return_value=False)), \
         patch.object(triage_job, "is_remediation_generation_enabled", new=AsyncMock(return_value=True)), \
         patch.object(triage_job, "enqueue_evaluation_job", return_value="eval-job-1"), \
         patch.object(triage_job, "get_primary_llm_price", new=AsyncMock(return_value={"input": 0.0, "output": 0.0})), \
         patch("src.triage_remediation.enqueue_remediation_job", return_value="remediation-job-1") as mock_enqueue_remediation:
        mock_saver_cls.from_conn_string = MagicMock(return_value=checkpointer_cm)

        await triage_job.run_triage_analysis(alert_id=1, triage_id="thread-1")

    mock_enqueue_remediation.assert_called_once_with(triage_id=42)
    assert triage_record.remediation_status == Status.QUEUED


@pytest.mark.asyncio
async def test_run_triage_analysis_skips_remediation_when_disabled(monkeypatch):
    monkeypatch.setenv("POSTGRES_CHECKPOINTER_CONN_STRING", "postgresql://fake")

    alert = MagicMock(id=1, payload={"alert": "data"})
    triage_record = MagicMock(id=42, thread_id="thread-1")
    eval_record = MagicMock()

    session = MagicMock()
    session.scalar = AsyncMock(side_effect=[alert, triage_record, eval_record])
    session.execute = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))
    session.commit = AsyncMock()

    orchestrator, checkpointer_cm = _build_common_mocks(session)

    with patch.object(triage_job, "async_db_session", return_value=AsyncSessionCtx(session)), \
         patch.object(triage_job.OrchestratorWorkflow, "build", new=AsyncMock(return_value=orchestrator)), \
         patch.object(triage_job, "AsyncPostgresSaver") as mock_saver_cls, \
         patch.object(triage_job, "is_chaos_system_enabled", new=AsyncMock(return_value=False)), \
         patch.object(triage_job, "is_remediation_generation_enabled", new=AsyncMock(return_value=False)), \
         patch.object(triage_job, "enqueue_evaluation_job", return_value="eval-job-1"), \
         patch.object(triage_job, "get_primary_llm_price", new=AsyncMock(return_value={"input": 0.0, "output": 0.0})), \
         patch("src.triage_remediation.enqueue_remediation_job") as mock_enqueue_remediation:
        mock_saver_cls.from_conn_string = MagicMock(return_value=checkpointer_cm)

        await triage_job.run_triage_analysis(alert_id=1, triage_id="thread-1")

    mock_enqueue_remediation.assert_not_called()
    assert triage_record.remediation_status != Status.QUEUED
