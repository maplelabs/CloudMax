"""Unit tests for CodeTriagerAgentExecutor request validation and failure
handling (A2A executor layer).

No real model, AWS, network, or MCP calls are made: the underlying
``CodeTriagingAgent`` is replaced with a stub before the executor is
constructed, and all workflow/queue interactions are mocked.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.agents.code_triaging_agent import a2a_executor as executor_module
from src.agents.code_triaging_agent.a2a_executor import (
    CodeTriagerAgentExecutor,
    _validate_triage_inputs,
)


@pytest.fixture
def executor(monkeypatch):
    """A CodeTriagerAgentExecutor with a stubbed-out CodeTriagingAgent."""
    monkeypatch.setattr(executor_module, "CodeTriagingAgent", MagicMock())
    ex = CodeTriagerAgentExecutor()
    ex._agent._run_triage_workflow_async = AsyncMock(return_value={"status": "success"})
    return ex


def make_context(message=None, context_id="ctx-1", task_id="task-1"):
    return SimpleNamespace(message=message, context_id=context_id, task_id=task_id)


# ---------------------------------------------------------------------------
# _validate_triage_inputs: size / format validation
# ---------------------------------------------------------------------------

def test_validate_triage_inputs_accepts_valid_input():
    _validate_triage_inputs("Traceback: boom", "owner/repo")  # should not raise


def test_validate_triage_inputs_rejects_oversized_error():
    with pytest.raises(ValueError, match="too large"):
        _validate_triage_inputs("x" * 50_001, "owner/repo")


def test_validate_triage_inputs_rejects_oversized_repository_name():
    with pytest.raises(ValueError, match="too long"):
        _validate_triage_inputs("boom", "o" * 101)


@pytest.mark.parametrize("bad_repo", ["no-slash", "owner/", "/repo", "owner/repo/extra", "owner repo"])
def test_validate_triage_inputs_rejects_invalid_repo_format(bad_repo):
    with pytest.raises(ValueError, match="Invalid repository format"):
        _validate_triage_inputs("boom", bad_repo)


# ---------------------------------------------------------------------------
# _extract_triage_inputs
# ---------------------------------------------------------------------------

def test_extract_triage_inputs_from_data_parts(executor, monkeypatch):
    monkeypatch.setattr(
        executor_module,
        "get_data_parts",
        lambda parts: [{"error": "boom", "repository": "owner/repo"}],
    )
    monkeypatch.setattr(executor_module, "get_message_text", lambda msg: "")

    context = make_context(message=SimpleNamespace(parts=["unused"]))
    error, repository = executor._extract_triage_inputs(context)

    assert error == "boom"
    assert repository == "owner/repo"


def test_extract_triage_inputs_falls_back_to_text_for_error(executor, monkeypatch):
    monkeypatch.setattr(
        executor_module, "get_data_parts", lambda parts: [{"repository": "owner/repo"}]
    )
    monkeypatch.setattr(executor_module, "get_message_text", lambda msg: "  plain text error  ")

    context = make_context(message=SimpleNamespace(parts=["unused"]))
    error, repository = executor._extract_triage_inputs(context)

    assert error == "plain text error"
    assert repository == "owner/repo"


def test_extract_triage_inputs_missing_message_raises(executor):
    with pytest.raises(ValueError, match="message is required"):
        executor._extract_triage_inputs(make_context(message=None))


def test_extract_triage_inputs_missing_error_raises(executor, monkeypatch):
    monkeypatch.setattr(executor_module, "get_data_parts", lambda parts: [])
    monkeypatch.setattr(executor_module, "get_message_text", lambda msg: "")

    with pytest.raises(ValueError, match="missing 'error'"):
        executor._extract_triage_inputs(make_context(message=SimpleNamespace(parts=[])))


def test_extract_triage_inputs_missing_repository_raises(executor, monkeypatch):
    monkeypatch.setattr(executor_module, "get_data_parts", lambda parts: [])
    monkeypatch.setattr(executor_module, "get_message_text", lambda msg: "boom")

    with pytest.raises(ValueError, match="missing 'repository'"):
        executor._extract_triage_inputs(make_context(message=SimpleNamespace(parts=[])))


# ---------------------------------------------------------------------------
# execute(): success and failure handling (provider/workflow errors)
# ---------------------------------------------------------------------------

@pytest.fixture
def valid_context():
    return make_context(message=SimpleNamespace(parts=[]))


async def _run_execute(executor, context):
    event_queue = MagicMock()
    event_queue.enqueue_event = AsyncMock()
    await executor.execute(context, event_queue)
    return event_queue


@pytest.mark.asyncio
async def test_execute_success_enqueues_completed_task(executor, valid_context, monkeypatch):
    executor._extract_triage_inputs = MagicMock(return_value=("boom", "owner/repo"))

    event_queue = await _run_execute(executor, valid_context)

    event_queue.enqueue_event.assert_awaited_once()
    executor._agent._run_triage_workflow_async.assert_awaited_once_with(
        error="boom", repository="owner/repo"
    )


@pytest.mark.asyncio
async def test_execute_invalid_request_raises_value_error(executor, valid_context):
    executor._extract_triage_inputs = MagicMock(
        side_effect=ValueError("Triage request is missing 'error' content")
    )

    with pytest.raises(ValueError, match="Invalid request"):
        await _run_execute(executor, valid_context)


@pytest.mark.asyncio
async def test_execute_invalid_repository_format_raises_value_error(executor, valid_context):
    executor._extract_triage_inputs = MagicMock(return_value=("boom", "bad repo"))

    with pytest.raises(ValueError, match="Invalid request"):
        await _run_execute(executor, valid_context)


@pytest.mark.asyncio
async def test_execute_workflow_runtime_error_propagates(executor, valid_context):
    executor._extract_triage_inputs = MagicMock(return_value=("boom", "owner/repo"))
    executor._agent._run_triage_workflow_async = AsyncMock(
        side_effect=RuntimeError("LLM rate limit exceeded - please retry later")
    )

    with pytest.raises(RuntimeError, match="rate limit"):
        await _run_execute(executor, valid_context)


@pytest.mark.asyncio
async def test_execute_unexpected_error_wrapped_as_runtime_error(executor, valid_context):
    executor._extract_triage_inputs = MagicMock(return_value=("boom", "owner/repo"))
    executor._agent._run_triage_workflow_async = AsyncMock(
        side_effect=KeyError("unexpected")
    )

    with pytest.raises(RuntimeError, match="Internal error"):
        await _run_execute(executor, valid_context)


@pytest.mark.asyncio
async def test_cancel_is_a_noop(executor, valid_context):
    # Should not raise and should not touch the event queue.
    event_queue = MagicMock()
    await executor.cancel(valid_context, event_queue)
    event_queue.enqueue_event.assert_not_called()
