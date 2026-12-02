"""
Unit tests for group triage service (src.alert_grouping.services.group_triage_service).

All external dependencies (DB session, LangGraph checkpointer, orchestrator,
usage callbacks, pricing) are mocked.
"""
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.alert_grouping.services.group_triage_service import (
    capture_ai_analysis,
    triage_alert_group,
)

pytestmark = pytest.mark.asyncio


class FakeAIMessage:
    def __init__(self, content, tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls or []


class TestCaptureAiAnalysis:
    def test_returns_last_meaningful_ai_message(self):
        from langchain_core.messages import AIMessage

        messages = [
            AIMessage(content="short"),
            AIMessage(content="This is a long enough meaningful analysis response."),
        ]
        result = capture_ai_analysis(messages, "orchestrator")
        assert result == "This is a long enough meaningful analysis response."

    def test_skips_messages_with_tool_calls(self):
        from langchain_core.messages import AIMessage

        messages = [
            AIMessage(
                content="This has tool calls and should be skipped entirely here.",
                tool_calls=[{"name": "foo", "args": {}, "id": "1"}],
            ),
        ]
        result = capture_ai_analysis(messages, "orchestrator")
        assert result is None

    def test_returns_none_when_no_ai_messages(self):
        from langchain_core.messages import HumanMessage

        messages = [HumanMessage(content="hi")]
        assert capture_ai_analysis(messages, "orchestrator") is None


@pytest.fixture(autouse=True)
def env_vars(monkeypatch):
    monkeypatch.setenv("POSTGRES_CHECKPOINTER_CONN_STRING", "postgresql://fake")
    monkeypatch.setenv("ENABLE_TOKEN_RATE_LIMITING", "false")
    monkeypatch.setenv("LANGFUSE_TRACING", "false")


def _make_group(group_id=1, created_at=None, updated_at=None):
    from datetime import datetime, timezone

    now = created_at or datetime(2026, 1, 1, tzinfo=timezone.utc)
    group = MagicMock()
    group.id = group_id
    group.group_name = "Test Group"
    group.created_at = now
    group.updated_at = updated_at or now
    return group


def _make_alert(alert_id, created_at):
    alert = MagicMock()
    alert.id = alert_id
    alert.alert_name = f"Alert{alert_id}"
    alert.severity = MagicMock(value="P1")
    alert.created_at = created_at
    alert.alert_source = "prometheus"
    alert.payload = {"labels": {}, "annotations": {}}
    return alert


class TestTriageAlertGroup:
    async def test_raises_when_group_not_found(self):
        session = AsyncMock()
        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = None
        session.execute = AsyncMock(return_value=result_mock)

        with pytest.raises(ValueError, match="not found"):
            await triage_alert_group(session, group_id=999, thread_id="t1")

    async def test_raises_when_no_alerts_in_group(self):
        from datetime import datetime, timezone

        session = AsyncMock()
        group = _make_group()
        group_result = MagicMock()
        group_result.scalar_one_or_none.return_value = group

        alerts_result = MagicMock()
        alerts_result.scalars.return_value.all.return_value = []

        session.execute = AsyncMock(side_effect=[group_result, alerts_result])

        with pytest.raises(ValueError, match="No alerts found"):
            await triage_alert_group(session, group_id=1, thread_id="t1")

    async def test_successful_triage_returns_metrics(self):
        from datetime import datetime, timezone

        session = AsyncMock()
        group = _make_group()
        group_result = MagicMock()
        group_result.scalar_one_or_none.return_value = group

        alert1 = _make_alert(1, datetime(2026, 1, 1, tzinfo=timezone.utc))
        alerts_result = MagicMock()
        alerts_result.scalars.return_value.all.return_value = [alert1]

        session.execute = AsyncMock(side_effect=[group_result, alerts_result])

        mock_orchestrator = MagicMock()
        mock_compiled = MagicMock()
        mock_orchestrator.compile.return_value = mock_compiled

        async def fake_astream(*args, **kwargs):
            from langchain_core.messages import AIMessage

            yield (
                ("orchestrator",),
                {
                    "orchestrator": {
                        "messages": [
                            AIMessage(content="The root cause is a database outage incident.")
                        ]
                    }
                },
            )

        mock_compiled.astream = fake_astream

        mock_checkpointer = AsyncMock()
        mock_checkpointer.setup = AsyncMock()

        mock_checkpointer_cm = MagicMock()
        mock_checkpointer_cm.__aenter__ = AsyncMock(return_value=mock_checkpointer)
        mock_checkpointer_cm.__aexit__ = AsyncMock(return_value=False)

        with patch(
            "src.alert_grouping.services.group_triage_service.OrchestratorWorkflow.build",
            new=AsyncMock(return_value=mock_orchestrator),
        ), patch(
            "src.alert_grouping.services.group_triage_service.AsyncPostgresSaver.from_conn_string",
            return_value=mock_checkpointer_cm,
        ), patch(
            "src.alert_grouping.services.group_triage_service.get_primary_llm_price",
            new=AsyncMock(return_value={"input": 0.001, "output": 0.002}),
        ):
            result = await triage_alert_group(session, group_id=1, thread_id="t1")

        assert "root cause" in result["root_cause_summary"].lower()
        assert result["tokens_used"] == 0
        assert result["price_usd"] == 0.0
        assert "p95_latency_sec" in result["llm_metrics"]
        assert result["processing_time_sec"] >= 0
