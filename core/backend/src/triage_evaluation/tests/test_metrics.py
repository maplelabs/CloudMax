"""
Unit tests for triage_evaluation/metrics/*.py.

GEval / MultiTurnMCPUseMetric / MCPTaskCompletionMetric are mocked so these
tests run fully offline without live LLM credentials.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from deepeval.test_case import Turn

# Must be imported before src.triage_evaluation to avoid a circular import.
import src.triage  # noqa: F401

from src.triage_evaluation.metrics.root_cause_accuracy import RootCauseAccuracyMetric
from src.triage_evaluation.metrics.orchestrator_metrics import OrchestratorMetrics
from src.triage_evaluation.metrics.sub_agent_metrics import SubAgentMetrics


# ---------------------------------------------------------------------------
# RootCauseAccuracyMetric
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_root_cause_accuracy_returns_zero_when_no_actual_rca():
    with patch(
        "src.triage_evaluation.metrics.root_cause_accuracy.GEval"
    ) as mock_geval:
        mock_geval.return_value = MagicMock()
        metric = RootCauseAccuracyMetric(MagicMock(), "alert", {"k": "v"})

    empty_message = MagicMock(content="   ")
    result = await metric.evaluate([empty_message], "expected rca")

    assert result["score"] == 0.0
    assert "No final orchestrator RCA" in result["reason"]


@pytest.mark.asyncio
async def test_root_cause_accuracy_evaluates_and_scores():
    mock_metric_instance = MagicMock()
    mock_metric_instance.a_measure = AsyncMock()
    mock_metric_instance.score = 0.8
    mock_metric_instance.reason = "Matches primary failure"

    with patch(
        "src.triage_evaluation.metrics.root_cause_accuracy.GEval",
        return_value=mock_metric_instance,
    ):
        metric = RootCauseAccuracyMetric(MagicMock(), "alert", {"k": "v"})

    message = MagicMock(content="Database connection pool exhausted")
    result = await metric.evaluate([message], "expected rca")

    mock_metric_instance.a_measure.assert_awaited_once()
    assert result["score"] == 80.0
    assert result["reason"] == "Matches primary failure"


# ---------------------------------------------------------------------------
# OrchestratorMetrics
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_orchestrator_evaluate_agent_utilization_success():
    mock_coord = MagicMock()
    mock_coord.a_measure = AsyncMock()
    mock_coord.score = 0.5
    mock_coord.tools_scores_reasons_list = [("tool1", "did well")]

    with patch(
        "src.triage_evaluation.metrics.orchestrator_metrics.MultiTurnMCPUseMetric",
        return_value=mock_coord,
    ), patch(
        "src.triage_evaluation.metrics.orchestrator_metrics.MCPTaskCompletionMetric",
        return_value=MagicMock(),
    ):
        metrics = OrchestratorMetrics(MagicMock(), "alert", {"k": "v"})

    result = await metrics.evaluate_agent_utilization([])

    assert result["score"] == 50.0
    assert result["reason"] == "did well"


@pytest.mark.asyncio
async def test_orchestrator_evaluate_agent_utilization_handles_exception():
    mock_coord = MagicMock()
    mock_coord.a_measure = AsyncMock(side_effect=RuntimeError("llm error"))

    with patch(
        "src.triage_evaluation.metrics.orchestrator_metrics.MultiTurnMCPUseMetric",
        return_value=mock_coord,
    ), patch(
        "src.triage_evaluation.metrics.orchestrator_metrics.MCPTaskCompletionMetric",
        return_value=MagicMock(),
    ):
        metrics = OrchestratorMetrics(MagicMock(), "alert", {"k": "v"})

    result = await metrics.evaluate_agent_utilization([])

    assert result["score"] == 0.0
    assert "llm error" in result["reason"]


@pytest.mark.asyncio
async def test_orchestrator_evaluate_task_completion_success():
    mock_task = MagicMock()
    mock_task.a_measure = AsyncMock()
    mock_task.score = 1.0
    mock_task.scores_reasons_list = [("overall", "completed task")]

    with patch(
        "src.triage_evaluation.metrics.orchestrator_metrics.MultiTurnMCPUseMetric",
        return_value=MagicMock(),
    ), patch(
        "src.triage_evaluation.metrics.orchestrator_metrics.MCPTaskCompletionMetric",
        return_value=mock_task,
    ):
        metrics = OrchestratorMetrics(MagicMock(), "alert", {"k": "v"})

    result = await metrics.evaluate_task_completion([])

    assert result["score"] == 100.0
    assert result["reason"] == "completed task"


# ---------------------------------------------------------------------------
# SubAgentMetrics
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_sub_agent_tool_utilization_returns_default_when_no_conversations():
    metrics = SubAgentMetrics(MagicMock(), "alert", {"k": "v"})

    result = await metrics.evaluate_tool_utilization([])

    assert result["score"] == 0.0
    assert "No sub-agent conversations" in result["reason"]


@pytest.mark.asyncio
async def test_sub_agent_task_completion_returns_default_when_no_conversations():
    metrics = SubAgentMetrics(MagicMock(), "alert", {"k": "v"})

    result = await metrics.evaluate_task_completion([])

    assert result["score"] == 0.0
    assert "No sub-agent conversations" in result["reason"]


@pytest.mark.asyncio
async def test_sub_agent_tool_utilization_averages_scores_across_agents():
    mock_metric_a = MagicMock()
    mock_metric_a.a_measure = AsyncMock()
    mock_metric_a.score = 0.6
    mock_metric_a.tools_scores_reasons_list = [("t1", "ok")]
    mock_metric_a.args_scores_reasons_list = []

    mock_metric_b = MagicMock()
    mock_metric_b.a_measure = AsyncMock()
    mock_metric_b.score = 1.0
    mock_metric_b.tools_scores_reasons_list = [("t2", "great")]
    mock_metric_b.args_scores_reasons_list = []

    metrics = SubAgentMetrics(MagicMock(), "alert", {"k": "v"})
    metrics.mcp_servers = []

    conversations = [
        ("agent_a", "history_a", [Turn(role="assistant", content="turn1")]),
        ("agent_b", "history_b", [Turn(role="assistant", content="turn2")]),
    ]

    with patch(
        "src.triage_evaluation.metrics.sub_agent_metrics.MultiTurnMCPUseMetric",
        side_effect=[mock_metric_a, mock_metric_b],
    ):
        result = await metrics.evaluate_tool_utilization(conversations)

    # avg of 0.6 and 1.0 -> 0.8 -> *100 = 80.0
    assert result["score"] == 80.0


@pytest.mark.asyncio
async def test_sub_agent_tool_utilization_handles_metric_exception():
    failing_metric = MagicMock()
    failing_metric.a_measure = AsyncMock(side_effect=RuntimeError("boom"))

    metrics = SubAgentMetrics(MagicMock(), "alert", {"k": "v"})
    metrics.mcp_servers = []

    conversations = [("agent_a", "history_a", [Turn(role="assistant", content="turn1")])]

    with patch(
        "src.triage_evaluation.metrics.sub_agent_metrics.MultiTurnMCPUseMetric",
        return_value=failing_metric,
    ):
        result = await metrics.evaluate_tool_utilization(conversations)

    assert result["score"] == 0.0
