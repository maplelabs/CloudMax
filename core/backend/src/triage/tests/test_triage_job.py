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


class FakeAstreamFinalChunkHasNoContent:
    """Async generator yielding the real analysis first, then a trailing handoff chunk
    with no plain-text content -- reproducing a real successful triage (confirmed live
    against a deployed demo) where the orchestrator's last streamed update is a
    tool-call/handoff message, not its final analysis."""

    def __aiter__(self):
        async def gen():
            analysis = AIMessage(content="This is the final root cause analysis summary.")
            yield ("orchestrator",), {"orchestrator": {"messages": [analysis]}}
            handoff = AIMessage(content="", tool_calls=[{"name": "transfer_back", "args": {}, "id": "1"}])
            yield ("orchestrator",), {"orchestrator": {"messages": [handoff]}}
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
         patch.object(triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=False)), \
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
         patch.object(triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=False)), \
         patch.object(triage_job, "enqueue_evaluation_job", return_value="eval-job-1"), \
         patch.object(triage_job, "get_primary_llm_price", new=AsyncMock(return_value={"input": 0.0, "output": 0.0})), \
         patch("src.triage_remediation.enqueue_remediation_job") as mock_enqueue_remediation:
        mock_saver_cls.from_conn_string = MagicMock(return_value=checkpointer_cm)

        await triage_job.run_triage_analysis(alert_id=1, triage_id="thread-1")

    mock_enqueue_remediation.assert_not_called()
    assert triage_record.remediation_status is None


@pytest.mark.asyncio
async def test_run_triage_analysis_skips_incident_intelligence_when_disabled(monkeypatch):
    """Flag OFF: no similarity-context lookup, no incidents row, no incident-sync job --
    byte-for-byte today's main behavior."""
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
         patch.object(triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=False)), \
         patch.object(triage_job, "enqueue_evaluation_job", return_value="eval-job-1"), \
         patch.object(triage_job, "get_primary_llm_price", new=AsyncMock(return_value={"input": 0.0, "output": 0.0})), \
         patch.object(triage_job, "get_similarity_context_for_alert", new=AsyncMock(return_value="should not be called")) as mock_similarity, \
         patch("src.triage_incident_intelligence.enqueue_incident_sync_job") as mock_enqueue_sync:
        mock_saver_cls.from_conn_string = MagicMock(return_value=checkpointer_cm)

        await triage_job.run_triage_analysis(alert_id=1, triage_id="thread-1")

    mock_similarity.assert_not_called()
    mock_enqueue_sync.assert_not_called()
    assert triage_record.incident_intelligence_status != Status.ERROR
    # The orchestrator prompt must be byte-for-byte main's -- no "SIMILAR INCIDENTS" section.
    sent_prompt = orchestrator.compile.return_value.astream.call_args.kwargs["input"]["messages"][0].content
    assert "SIMILAR SUCCESSFULLY TRIAGED INCIDENTS" not in sent_prompt


@pytest.mark.asyncio
async def test_run_triage_analysis_enqueues_incident_sync_when_enabled(monkeypatch):
    """Flag ON: similarity context is fetched and included in the prompt, and the
    incident-sync job is enqueued after triage success -- RCA parsing itself stays
    off this critical path (no ensure_incident_for_alert/parse_structured_rca call here)."""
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
         patch.object(triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=True)), \
         patch.object(triage_job, "enqueue_evaluation_job", return_value="eval-job-1"), \
         patch.object(triage_job, "get_primary_llm_price", new=AsyncMock(return_value={"input": 0.0, "output": 0.0})), \
         patch.object(triage_job, "get_similarity_context_for_alert",
                      new=AsyncMock(return_value="No similar incidents were retrieved.")) as mock_similarity, \
         patch("src.triage_incident_intelligence.enqueue_incident_sync_job",
               return_value="sync-job-1") as mock_enqueue_sync:
        mock_saver_cls.from_conn_string = MagicMock(return_value=checkpointer_cm)

        await triage_job.run_triage_analysis(alert_id=1, triage_id="thread-1")

    mock_similarity.assert_called_once_with(session, alert)
    mock_enqueue_sync.assert_called_once_with(triage_id=42)
    assert triage_record.incident_intelligence_status != Status.ERROR
    sent_prompt = orchestrator.compile.return_value.astream.call_args.kwargs["input"]["messages"][0].content
    assert "SIMILAR SUCCESSFULLY TRIAGED INCIDENTS" in sent_prompt
    assert "No similar incidents were retrieved." in sent_prompt


@pytest.mark.asyncio
async def test_run_triage_analysis_omits_similarity_section_when_context_empty(monkeypatch):
    """Flag ON but similarity lookup failed (returns ""): the prompt must omit the
    "SIMILAR INCIDENTS" section entirely, not render it dangling/empty."""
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
         patch.object(triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=True)), \
         patch.object(triage_job, "enqueue_evaluation_job", return_value="eval-job-1"), \
         patch.object(triage_job, "get_primary_llm_price", new=AsyncMock(return_value={"input": 0.0, "output": 0.0})), \
         patch.object(triage_job, "get_similarity_context_for_alert", new=AsyncMock(return_value="")), \
         patch("src.triage_incident_intelligence.enqueue_incident_sync_job", return_value="sync-job-1"):
        mock_saver_cls.from_conn_string = MagicMock(return_value=checkpointer_cm)

        await triage_job.run_triage_analysis(alert_id=1, triage_id="thread-1")

    sent_prompt = orchestrator.compile.return_value.astream.call_args.kwargs["input"]["messages"][0].content
    assert "SIMILAR SUCCESSFULLY TRIAGED INCIDENTS" not in sent_prompt


@pytest.mark.asyncio
async def test_run_triage_analysis_incident_sync_enqueue_failure_sets_error_status(monkeypatch):
    """If enqueuing the incident-sync job itself raises, the triage must still stay
    SUCCESS (checked implicitly by this not raising) and incident_intelligence_status
    must be set to ERROR -- mirroring the remediation-enqueue-failure handling."""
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
         patch.object(triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=True)), \
         patch.object(triage_job, "enqueue_evaluation_job", return_value="eval-job-1"), \
         patch.object(triage_job, "get_primary_llm_price", new=AsyncMock(return_value={"input": 0.0, "output": 0.0})), \
         patch.object(triage_job, "get_similarity_context_for_alert", new=AsyncMock(return_value="")), \
         patch("src.triage_incident_intelligence.enqueue_incident_sync_job",
               side_effect=RuntimeError("redis down")):
        mock_saver_cls.from_conn_string = MagicMock(return_value=checkpointer_cm)

        await triage_job.run_triage_analysis(alert_id=1, triage_id="thread-1")

    assert triage_record.status == Status.SUCCESS
    assert triage_record.incident_intelligence_status == Status.ERROR


@pytest.mark.asyncio
async def test_run_triage_analysis_commits_remediation_status_before_incident_sync_enqueue(monkeypatch):
    """Phase 2 step 2's commit-ordering fix: triage_record.remediation_status must be
    committed (QUEUED) strictly BEFORE enqueue_incident_sync_job is called, since the
    incident-sync job reads remediation_status from its own fresh DB session to decide
    Mode A vs Mode B. Assert the actual call order, not just that both eventually happen."""
    monkeypatch.setenv("POSTGRES_CHECKPOINTER_CONN_STRING", "postgresql://fake")

    alert = MagicMock(id=1, payload={"alert": "data"})
    triage_record = MagicMock(id=42, thread_id="thread-1")
    eval_record = MagicMock()

    session = MagicMock()
    session.scalar = AsyncMock(side_effect=[alert, triage_record, eval_record])
    session.execute = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))

    call_order = []

    async def record_commit(*args, **kwargs):
        # Capture the exact value of remediation_status at each commit so we can tell
        # whether the QUEUED write landed before the enqueue call below.
        call_order.append(("commit", triage_record.remediation_status))

    session.commit = AsyncMock(side_effect=record_commit)

    orchestrator, checkpointer_cm = _build_common_mocks(session)

    def record_enqueue_sync(*args, **kwargs):
        call_order.append(("enqueue_incident_sync_job", triage_record.remediation_status))
        return "sync-job-1"

    with patch.object(triage_job, "async_db_session", return_value=AsyncSessionCtx(session)), \
         patch.object(triage_job.OrchestratorWorkflow, "build", new=AsyncMock(return_value=orchestrator)), \
         patch.object(triage_job, "AsyncPostgresSaver") as mock_saver_cls, \
         patch.object(triage_job, "is_chaos_system_enabled", new=AsyncMock(return_value=False)), \
         patch.object(triage_job, "is_remediation_generation_enabled", new=AsyncMock(return_value=True)), \
         patch.object(triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=True)), \
         patch.object(triage_job, "enqueue_evaluation_job", return_value="eval-job-1"), \
         patch.object(triage_job, "get_primary_llm_price", new=AsyncMock(return_value={"input": 0.0, "output": 0.0})), \
         patch.object(triage_job, "get_similarity_context_for_alert", new=AsyncMock(return_value="")), \
         patch("src.triage_remediation.enqueue_remediation_job", return_value="remediation-job-1"), \
         patch("src.triage_incident_intelligence.enqueue_incident_sync_job", side_effect=record_enqueue_sync):
        mock_saver_cls.from_conn_string = MagicMock(return_value=checkpointer_cm)

        await triage_job.run_triage_analysis(alert_id=1, triage_id="thread-1")

    # Find the commit that set remediation_status to QUEUED, and the incident-sync
    # enqueue call -- the QUEUED commit must come first, and the enqueue call must see
    # remediation_status already QUEUED (not None/unset).
    queued_commit_index = next(
        i for i, (kind, status) in enumerate(call_order)
        if kind == "commit" and status == Status.QUEUED
    )
    enqueue_index = next(i for i, (kind, _) in enumerate(call_order) if kind == "enqueue_incident_sync_job")

    assert queued_commit_index < enqueue_index
    assert call_order[enqueue_index][1] == Status.QUEUED


@pytest.mark.asyncio
async def test_run_triage_analysis_keeps_last_real_analysis_when_final_chunk_is_a_handoff(monkeypatch):
    """A successful triage must not end up with root_cause_summary=None just because the
    orchestrator's last streamed chunk happens to be a content-less handoff/tool-call
    message -- that silently breaks GET /{id}/root-cause (its response model requires a
    non-null str), confirmed live against a real deployed instance."""
    monkeypatch.setenv("POSTGRES_CHECKPOINTER_CONN_STRING", "postgresql://fake")

    alert = MagicMock(id=1, payload={"alert": "data"})
    triage_record = MagicMock(id=42, thread_id="thread-1", root_cause_summary=None)
    eval_record = MagicMock()

    session = MagicMock()
    session.scalar = AsyncMock(side_effect=[alert, triage_record, eval_record])
    session.execute = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))
    session.commit = AsyncMock()

    orchestrator = MagicMock()
    compiled_orchestrator = MagicMock()
    compiled_orchestrator.astream = MagicMock(return_value=FakeAstreamFinalChunkHasNoContent())
    orchestrator.compile = MagicMock(return_value=compiled_orchestrator)

    checkpointer_cm = MagicMock()
    checkpointer_cm.__aenter__ = AsyncMock(return_value=MagicMock(setup=AsyncMock()))
    checkpointer_cm.__aexit__ = AsyncMock(return_value=False)

    with patch.object(triage_job, "async_db_session", return_value=AsyncSessionCtx(session)), \
         patch.object(triage_job.OrchestratorWorkflow, "build", new=AsyncMock(return_value=orchestrator)), \
         patch.object(triage_job, "AsyncPostgresSaver") as mock_saver_cls, \
         patch.object(triage_job, "is_chaos_system_enabled", new=AsyncMock(return_value=False)), \
         patch.object(triage_job, "is_remediation_generation_enabled", new=AsyncMock(return_value=False)), \
         patch.object(triage_job, "is_incident_intelligence_enabled", new=AsyncMock(return_value=False)), \
         patch.object(triage_job, "enqueue_evaluation_job", return_value="eval-job-1"), \
         patch.object(triage_job, "get_primary_llm_price", new=AsyncMock(return_value={"input": 0.0, "output": 0.0})):
        mock_saver_cls.from_conn_string = MagicMock(return_value=checkpointer_cm)

        await triage_job.run_triage_analysis(alert_id=1, triage_id="thread-1")

    assert triage_record.root_cause_summary == "This is the final root cause analysis summary."
