"""
Unit tests for src/triage/agent_tools/knowledge_rag.py

External boundaries mocked:
- embedding manager (get_embedding_manager_async)
- async_db_session / DB query execution
- secondary LLM (get_secondary_llm_async)

We focus on the deterministic parsing/formatting helpers and the
branching logic in search_in_knowledge_base_async, without making any
real DB, embedding, or LLM calls.
"""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.documents import Document

from src.triage.agent_tools.knowledge_rag import (
    parse_llm_response,
    format_selected_runbooks,
    search_in_knowledge_base_async,
)


class TestParseLlmResponse:
    def test_parses_valid_json_array(self):
        assert parse_llm_response('["runbook:5", "runbook:8"]') == ["runbook:5", "runbook:8"]

    def test_parses_empty_json_array(self):
        assert parse_llm_response("[]") == []

    def test_falls_back_to_regex_on_invalid_json(self):
        text = "I recommend runbook:3 and runbook:12 for this issue."
        assert parse_llm_response(text) == ["runbook:3", "runbook:12"]

    def test_returns_empty_list_when_nothing_matches(self):
        assert parse_llm_response("no runbooks here") == []


class TestFormatSelectedRunbooks:
    def test_returns_message_for_empty_list(self):
        result = format_selected_runbooks([])
        assert "No relevant runbooks" in result

    def test_formats_documents_with_title_and_source(self):
        doc = Document(
            page_content="Do X then Y",
            metadata={"title": "Fix Memory Leak", "source": "runbook:1"},
        )
        result = format_selected_runbooks([doc])
        assert "Fix Memory Leak" in result
        assert "runbook:1" in result
        assert "Do X then Y" in result


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows

    def all(self):
        return self._rows


def _FakeRow(id, title, content, distance):
    """Build a row shaped like a real SQLAlchemy Row from
    select(RunbookDBModel, distance.label("distance")) -- i.e. accessible via
    row.Runbook.id/.title/.content and row.distance -- matching what
    find_runbook_matches() reads internally."""
    return SimpleNamespace(
        Runbook=SimpleNamespace(id=id, title=title, content=content),
        distance=distance,
    )


@pytest.mark.asyncio
class TestSearchInKnowledgeBaseAsync:
    async def _run_with_mocks(self, rows, llm_response_text):
        mock_embedding_model = MagicMock()
        mock_embedding_model.aembed_query = AsyncMock(return_value=[0.1, 0.2, 0.3])
        mock_embedding_manager = MagicMock()
        mock_embedding_manager.get_embedding_model.return_value = mock_embedding_model

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=_FakeResult(rows))

        @asynccontextmanager
        async def fake_async_db_session():
            yield mock_db

        mock_llm = MagicMock()
        mock_llm.invoke.return_value = MagicMock(content=llm_response_text)

        with patch(
            "src.triage.agent_tools.knowledge_rag.get_embedding_manager_async",
            AsyncMock(return_value=mock_embedding_manager),
        ), patch(
            "src.triage.agent_tools.knowledge_rag.async_db_session",
            fake_async_db_session,
        ), patch(
            "src.triage.agent_tools.knowledge_rag.get_secondary_llm_async",
            AsyncMock(return_value=mock_llm),
        ):
            return await search_in_knowledge_base_async("why is memory high?")

    async def test_no_documents_found_returns_fallback_message(self):
        result = await self._run_with_mocks(rows=[], llm_response_text="[]")
        assert "don't have relevant information" in result

    async def test_llm_selects_no_runbooks_returns_fallback_message(self):
        rows = [_FakeRow(1, "Memory Runbook", "content here", 0.1)]
        result = await self._run_with_mocks(rows=rows, llm_response_text="[]")
        assert "don't have relevant information" in result

    async def test_llm_selects_relevant_runbook_returns_formatted_content(self):
        rows = [_FakeRow(5, "Memory Runbook", "Investigate memory usage", 0.1)]
        result = await self._run_with_mocks(
            rows=rows, llm_response_text='["runbook:5"]'
        )
        assert "Memory Runbook" in result
        assert "Investigate memory usage" in result

    async def test_below_min_similarity_match_is_excluded_from_result(self):
        # The Python post-filter (similarity_score < KNOWLEDGE_BASE_MIN_SIMILARITY)
        # added when this moved from a SQL WHERE clause to find_runbook_matches()
        # + Python filtering had zero test coverage before this test. Threshold
        # is 0.50: distance=0.1 -> similarity 0.9 (passes); distance=0.9 ->
        # similarity 0.1 (fails, must never reach the final answer even though
        # the fake LLM 'selects' both).
        rows = [
            _FakeRow(5, "Memory Runbook", "Investigate memory usage", 0.1),
            _FakeRow(9, "Unrelated Runbook", "Totally unrelated content", 0.9),
        ]
        result = await self._run_with_mocks(
            rows=rows, llm_response_text='["runbook:5", "runbook:9"]'
        )
        assert "Investigate memory usage" in result
        assert "Totally unrelated content" not in result

    async def test_calls_find_runbook_matches_with_require_approved_false(self):
        """This tool must keep considering drafts/flagged (needs_review=True)
        runbooks as LLM-judged context, not just approved ones -- confirms the
        migration to the shared find_runbook_matches() didn't silently narrow
        the search to require_approved=True (today's/pre-migration behavior)."""
        mock_embedding_model = MagicMock()
        mock_embedding_model.aembed_query = AsyncMock(return_value=[0.1, 0.2, 0.3])
        mock_embedding_manager = MagicMock()
        mock_embedding_manager.get_embedding_model.return_value = mock_embedding_model

        mock_llm = MagicMock()
        mock_llm.invoke.return_value = MagicMock(content="[]")

        mock_db = AsyncMock()

        @asynccontextmanager
        async def fake_async_db_session():
            yield mock_db

        fake_find_matches = AsyncMock(return_value=[])
        with patch(
            "src.triage.agent_tools.knowledge_rag.get_embedding_manager_async",
            AsyncMock(return_value=mock_embedding_manager),
        ), patch(
            "src.triage.agent_tools.knowledge_rag.async_db_session",
            fake_async_db_session,
        ), patch(
            "src.server.services.runbook_similarity.find_runbook_matches",
            fake_find_matches,
        ), patch(
            "src.triage.agent_tools.knowledge_rag.get_secondary_llm_async",
            AsyncMock(return_value=mock_llm),
        ):
            await search_in_knowledge_base_async("why is memory high?")

        fake_find_matches.assert_awaited_once()
        assert fake_find_matches.await_args.kwargs["require_approved"] is False

    async def test_llm_error_returns_error_message(self):
        mock_embedding_model = MagicMock()
        mock_embedding_model.aembed_query = AsyncMock(return_value=[0.1, 0.2])
        mock_embedding_manager = MagicMock()
        mock_embedding_manager.get_embedding_model.return_value = mock_embedding_model

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(
            return_value=_FakeResult([_FakeRow(1, "T", "C", 0.1)])
        )

        @asynccontextmanager
        async def fake_async_db_session():
            yield mock_db

        mock_llm = MagicMock()
        mock_llm.invoke.side_effect = RuntimeError("LLM timeout")

        with patch(
            "src.triage.agent_tools.knowledge_rag.get_embedding_manager_async",
            AsyncMock(return_value=mock_embedding_manager),
        ), patch(
            "src.triage.agent_tools.knowledge_rag.async_db_session",
            fake_async_db_session,
        ), patch(
            "src.triage.agent_tools.knowledge_rag.get_secondary_llm_async",
            AsyncMock(return_value=mock_llm),
        ):
            result = await search_in_knowledge_base_async("query")

        assert "encountered an error" in result

    async def test_invalid_embedding_type_returns_generic_error(self):
        mock_embedding_model = MagicMock()
        mock_embedding_model.aembed_query = AsyncMock(return_value=12345)  # not iterable
        mock_embedding_manager = MagicMock()
        mock_embedding_manager.get_embedding_model.return_value = mock_embedding_model

        with patch(
            "src.triage.agent_tools.knowledge_rag.get_embedding_manager_async",
            AsyncMock(return_value=mock_embedding_manager),
        ):
            result = await search_in_knowledge_base_async("query")

        assert "encountered an error while searching" in result


@pytest.mark.asyncio
class TestRecordInvestigationUsage:
    """Phase 6: record_runbook_usage(event_type='investigation') hook."""

    async def _run_with_mocks(
        self,
        rows,
        llm_response_text,
        incident_intelligence_enabled,
        record_usage_mock=None,
    ):
        mock_embedding_model = MagicMock()
        mock_embedding_model.aembed_query = AsyncMock(return_value=[0.1, 0.2, 0.3])
        mock_embedding_manager = MagicMock()
        mock_embedding_manager.get_embedding_model.return_value = mock_embedding_model

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=_FakeResult(rows))

        @asynccontextmanager
        async def fake_async_db_session():
            yield mock_db

        mock_llm = MagicMock()
        mock_llm.invoke.return_value = MagicMock(content=llm_response_text)

        if record_usage_mock is None:
            record_usage_mock = AsyncMock()

        with patch(
            "src.triage.agent_tools.knowledge_rag.get_embedding_manager_async",
            AsyncMock(return_value=mock_embedding_manager),
        ), patch(
            "src.triage.agent_tools.knowledge_rag.async_db_session",
            fake_async_db_session,
        ), patch(
            "src.triage.agent_tools.knowledge_rag.get_secondary_llm_async",
            AsyncMock(return_value=mock_llm),
        ), patch(
            "src.server.utilities.config.is_incident_intelligence_enabled",
            AsyncMock(return_value=incident_intelligence_enabled),
        ), patch(
            "src.server.services.incident_intelligence.record_runbook_usage",
            record_usage_mock,
        ):
            result = await search_in_knowledge_base_async("why is memory high?")

        return result, record_usage_mock

    async def test_flag_disabled_skips_usage_tracking_entirely(self):
        """Default/off state: zero behavioral drift -- record_runbook_usage must never
        even be attempted when incident_intelligence_enabled is False."""
        rows = [_FakeRow(5, "Memory Runbook", "Investigate memory usage", 0.1)]
        result, record_usage_mock = await self._run_with_mocks(
            rows=rows,
            llm_response_text='["runbook:5"]',
            incident_intelligence_enabled=False,
        )

        assert "Memory Runbook" in result
        record_usage_mock.assert_not_called()

    async def test_successful_call_records_usage_for_each_selected_runbook_only(self):
        """Only the final selected_docs (post similarity + hard-limit filtering) are
        tracked -- not every retrieved candidate."""
        rows = [
            _FakeRow(5, "Memory Runbook", "Investigate memory usage", 0.1),
            _FakeRow(9, "Unrelated Runbook", "Something else entirely", 0.15),
        ]
        record_usage_mock = AsyncMock()
        result, record_usage_mock = await self._run_with_mocks(
            rows=rows,
            llm_response_text='["runbook:5"]',  # LLM only selects runbook 5
            incident_intelligence_enabled=True,
            record_usage_mock=record_usage_mock,
        )

        assert "Memory Runbook" in result
        assert "Unrelated Runbook" not in result
        record_usage_mock.assert_awaited_once()
        _, kwargs = record_usage_mock.call_args
        assert kwargs["runbook_id"] == 5
        assert kwargs["event_type"] == "investigation"
        assert kwargs["actor_user_id"] is None

    async def test_usage_tracking_db_failure_does_not_affect_rag_answer(self):
        """A forced DB failure while recording usage must never degrade or fail the
        RAG tool's own answer."""
        rows = [_FakeRow(5, "Memory Runbook", "Investigate memory usage", 0.1)]
        record_usage_mock = AsyncMock(side_effect=RuntimeError("DB connection lost"))
        result, record_usage_mock = await self._run_with_mocks(
            rows=rows,
            llm_response_text='["runbook:5"]',
            incident_intelligence_enabled=True,
            record_usage_mock=record_usage_mock,
        )

        assert "Memory Runbook" in result
        assert "Investigate memory usage" in result
        record_usage_mock.assert_awaited_once()

    async def test_no_runbooks_selected_skips_usage_tracking(self):
        """When the LLM selects nothing, there is nothing to record (and the function
        returns early before reaching the usage-tracking hook)."""
        record_usage_mock = AsyncMock()
        result, record_usage_mock = await self._run_with_mocks(
            rows=[_FakeRow(1, "Memory Runbook", "content here", 0.1)],
            llm_response_text="[]",
            incident_intelligence_enabled=True,
            record_usage_mock=record_usage_mock,
        )

        assert "don't have relevant information" in result
        record_usage_mock.assert_not_called()
