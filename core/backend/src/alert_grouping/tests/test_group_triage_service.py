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
        ), patch(
            "src.alert_grouping.services.group_triage_service.is_incident_intelligence_enabled",
            new=AsyncMock(return_value=False),
        ) as mock_flag:
            result = await triage_alert_group(session, group_id=1, thread_id="t1")

        assert "root cause" in result["root_cause_summary"].lower()
        assert result["tokens_used"] == 0
        assert result["price_usd"] == 0.0
        assert "p95_latency_sec" in result["llm_metrics"]
        assert result["processing_time_sec"] >= 0
        # Flag OFF: no incident/structured-RCA fields in the return dict at all --
        # byte-for-byte today's main behavior (RCA parsing happens later, async).
        assert "incident_id" not in result
        assert "structured_rca" not in result
        mock_flag.assert_awaited()

    async def _run_triage_with_flag(self, incident_intelligence_enabled, similarity_context):
        """Shared setup for the incident-intelligence-flag tests below: returns the
        prompt content sent to the orchestrator and the full result dict."""
        from datetime import datetime, timezone

        session = AsyncMock()
        group = _make_group()
        group_result = MagicMock()
        group_result.scalar_one_or_none.return_value = group

        alert1 = _make_alert(1, datetime(2026, 1, 1, tzinfo=timezone.utc))
        alerts_result = MagicMock()
        alerts_result.scalars.return_value.all.return_value = [alert1]

        session.execute = AsyncMock(side_effect=[group_result, alerts_result])

        captured_prompt = {}

        mock_orchestrator = MagicMock()
        mock_compiled = MagicMock()
        mock_orchestrator.compile.return_value = mock_compiled

        async def fake_astream(*args, **kwargs):
            from langchain_core.messages import AIMessage

            captured_prompt["content"] = kwargs["input"]["messages"][0].content
            yield (
                ("orchestrator",),
                {"orchestrator": {"messages": [AIMessage(content='{"root_cause_summary": "db outage"}')]}},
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
            new=AsyncMock(return_value={"input": 0.0, "output": 0.0}),
        ), patch(
            "src.alert_grouping.services.group_triage_service.is_incident_intelligence_enabled",
            new=AsyncMock(return_value=incident_intelligence_enabled),
        ), patch(
            "src.alert_grouping.services.group_triage_service.get_similarity_context_for_group",
            new=AsyncMock(return_value=similarity_context),
        ) as mock_similarity:
            result = await triage_alert_group(session, group_id=1, thread_id="t1")

        return captured_prompt.get("content", ""), result, mock_similarity

    async def test_prompt_includes_similarity_section_when_flag_enabled(self):
        prompt, result, mock_similarity = await self._run_triage_with_flag(
            incident_intelligence_enabled=True,
            similarity_context="No similar incidents with successful triage and valid RCA, or approved runbooks, were retrieved.",
        )

        mock_similarity.assert_awaited_once()
        assert "SIMILAR SUCCESSFULLY TRIAGED INCIDENTS" in prompt
        assert "No similar incidents with successful triage" in prompt
        assert "Return only a JSON object with these fields" in prompt
        assert "incident_id" not in result
        assert "structured_rca" not in result

    async def test_prompt_omits_similarity_section_when_flag_disabled(self):
        prompt, result, mock_similarity = await self._run_triage_with_flag(
            incident_intelligence_enabled=False,
            similarity_context="should never be used",
        )

        mock_similarity.assert_not_awaited()
        assert "SIMILAR SUCCESSFULLY TRIAGED INCIDENTS" not in prompt
        assert "Return only a JSON object with these fields" not in prompt

    async def test_prompt_omits_similarity_section_when_context_empty(self):
        """Flag ON but the best-effort lookup failed (returns "") -- the prompt must
        omit the section entirely, not render it dangling/empty."""
        prompt, result, mock_similarity = await self._run_triage_with_flag(
            incident_intelligence_enabled=True,
            similarity_context="",
        )

        mock_similarity.assert_awaited_once()
        assert "SIMILAR SUCCESSFULLY TRIAGED INCIDENTS" not in prompt

    async def test_root_cause_summary_falls_back_when_analysis_empty(self):
        """No parse_structured_rca call here anymore, and no raise on empty content --
        byte-for-byte today's main behavior. RCA JSON parsing happens later, async,
        in the incident-sync job."""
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
            return
            yield  # pragma: no cover -- makes this an async generator that yields nothing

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
            new=AsyncMock(return_value={"input": 0.0, "output": 0.0}),
        ), patch(
            "src.alert_grouping.services.group_triage_service.is_incident_intelligence_enabled",
            new=AsyncMock(return_value=False),
        ):
            result = await triage_alert_group(session, group_id=1, thread_id="t1")

        assert result["root_cause_summary"] == "Analysis completed"

    async def test_root_cause_summary_survives_a_trailing_contentless_chunk(self):
        """A successful group triage must not end up with root_cause_summary falling back
        to "Analysis completed" just because the orchestrator's *last* streamed chunk
        happens to be a content-less handoff/tool-call message -- confirmed live against a
        real deployed instance, where this silently broke GET /{id}/root-cause for
        individual alerts (same `capture_ai_analysis` usage pattern as this file's)."""
        from datetime import datetime, timezone
        from langchain_core.messages import AIMessage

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
            yield (
                ("orchestrator",),
                {"orchestrator": {"messages": [AIMessage(content="The root cause is a database outage incident.")]}},
            )
            yield (
                ("orchestrator",),
                {"orchestrator": {"messages": [AIMessage(content="", tool_calls=[{"name": "transfer_back", "args": {}, "id": "1"}])]}},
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
            new=AsyncMock(return_value={"input": 0.0, "output": 0.0}),
        ), patch(
            "src.alert_grouping.services.group_triage_service.is_incident_intelligence_enabled",
            new=AsyncMock(return_value=False),
        ):
            result = await triage_alert_group(session, group_id=1, thread_id="t1")

        assert result["root_cause_summary"] == "The root cause is a database outage incident."
