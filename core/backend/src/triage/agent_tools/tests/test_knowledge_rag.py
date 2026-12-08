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


class _FakeRow:
    def __init__(self, id, title, content, distance):
        self.id = id
        self.title = title
        self.content = content
        self.distance = distance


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
