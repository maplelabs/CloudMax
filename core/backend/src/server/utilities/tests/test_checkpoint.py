"""
Unit tests for LangGraph checkpoint utilities (src.server.utilities.checkpoint).

AsyncPostgresSaver is fully mocked - no live Postgres required.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from src.server.utilities.checkpoint import CheckpointUtils


def _make_checkpointer_cm(checkpointer):
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=checkpointer)
    cm.__aexit__ = AsyncMock(return_value=False)
    return cm


class TestInit:
    def test_uses_explicit_conn_string(self):
        utils = CheckpointUtils(conn_string="postgresql://explicit")
        assert utils.conn_string == "postgresql://explicit"

    def test_uses_env_var_when_not_provided(self, monkeypatch):
        monkeypatch.setenv("POSTGRES_CHECKPOINTER_CONN_STRING", "postgresql://fromenv")
        utils = CheckpointUtils()
        assert utils.conn_string == "postgresql://fromenv"

    def test_raises_when_no_conn_string_available(self, monkeypatch):
        monkeypatch.delenv("POSTGRES_CHECKPOINTER_CONN_STRING", raising=False)
        with pytest.raises(ValueError):
            CheckpointUtils()


class TestListAllThreads:
    pytestmark = pytest.mark.asyncio

    async def test_returns_sorted_unique_thread_ids(self):
        utils = CheckpointUtils(conn_string="postgresql://fake")

        cp1 = MagicMock(config={"configurable": {"thread_id": "t2"}})
        cp2 = MagicMock(config={"configurable": {"thread_id": "t1"}})
        cp3 = MagicMock(config={"configurable": {"thread_id": "t2"}})

        checkpointer = MagicMock()
        checkpointer.setup = AsyncMock()

        async def fake_alist(_):
            for cp in (cp1, cp2, cp3):
                yield cp

        checkpointer.alist = fake_alist

        with patch(
            "src.server.utilities.checkpoint.AsyncPostgresSaver.from_conn_string",
            return_value=_make_checkpointer_cm(checkpointer),
        ):
            result = await utils.list_all_threads()

        assert result == ["t1", "t2"]

    async def test_returns_partial_results_on_iteration_error(self):
        utils = CheckpointUtils(conn_string="postgresql://fake")

        checkpointer = MagicMock()
        checkpointer.setup = AsyncMock()

        async def fake_alist(_):
            yield MagicMock(config={"configurable": {"thread_id": "t1"}})
            raise RuntimeError("corrupt data")

        checkpointer.alist = fake_alist

        with patch(
            "src.server.utilities.checkpoint.AsyncPostgresSaver.from_conn_string",
            return_value=_make_checkpointer_cm(checkpointer),
        ):
            result = await utils.list_all_threads()

        assert result == ["t1"]


class TestExtractAllMessages:
    pytestmark = pytest.mark.asyncio

    async def test_extracts_and_dedupes_messages_across_checkpoints(self):
        utils = CheckpointUtils(conn_string="postgresql://fake")

        human_msg = HumanMessage(content="hello")
        ai_msg = AIMessage(content="hi there")

        cp_old = MagicMock()
        cp_old.checkpoint = {"channel_values": {"messages": [human_msg]}}
        cp_old.metadata = {"step": 0}
        cp_old.config = {"configurable": {"checkpoint_id": "cp-0"}}

        cp_new = MagicMock()
        cp_new.checkpoint = {"channel_values": {"messages": [human_msg, ai_msg]}}
        cp_new.metadata = {"step": 1}
        cp_new.config = {"configurable": {"checkpoint_id": "cp-1"}}

        checkpointer = MagicMock()
        checkpointer.setup = AsyncMock()

        async def fake_alist(_config):
            for cp in (cp_new, cp_old):
                yield cp

        checkpointer.alist = fake_alist

        with patch(
            "src.server.utilities.checkpoint.AsyncPostgresSaver.from_conn_string",
            return_value=_make_checkpointer_cm(checkpointer),
        ):
            messages = await utils.extract_all_messages("thread-1")

        assert len(messages) == 2
        types = [m["type"] for m in messages]
        assert types == ["HumanMessage", "AIMessage"]


class TestGetTriageAnalysisMessages:
    pytestmark = pytest.mark.asyncio

    async def test_summarizes_message_counts_and_final_analysis(self):
        utils = CheckpointUtils(conn_string="postgresql://fake")

        formatted_messages = [
            {"index": 0, "type": "HumanMessage", "content": "q"},
            {"index": 1, "type": "AIMessage", "content": "a1"},
            {"index": 2, "type": "ToolMessage", "content": "tool-result"},
            {"index": 3, "type": "AIMessage", "content": "final answer"},
        ]

        with patch.object(
            utils, "extract_all_messages", new=AsyncMock(return_value=formatted_messages)
        ):
            result = await utils.get_triage_analysis_messages("thread-1")

        assert result["thread_id"] == "thread-1"
        assert result["total_messages"] == 4
        assert result["message_counts"] == {"human": 1, "ai": 2, "tool": 1}
        assert result["final_analysis"]["content"] == "final answer"
        assert result["analysis_complete"] is True

    async def test_no_ai_messages_means_incomplete(self):
        utils = CheckpointUtils(conn_string="postgresql://fake")

        with patch.object(
            utils, "extract_all_messages",
            new=AsyncMock(return_value=[{"index": 0, "type": "HumanMessage", "content": "q"}]),
        ):
            result = await utils.get_triage_analysis_messages("thread-1")

        assert result["final_analysis"] is None
        assert result["analysis_complete"] is False


class TestFormatMessage:
    def test_formats_langchain_message_with_tool_calls(self):
        utils = CheckpointUtils(conn_string="postgresql://fake")
        msg = AIMessage(
            content="calling a tool",
            tool_calls=[{"name": "search", "args": {"q": "x"}, "id": "call-1"}],
        )
        formatted = utils._format_message(msg, 0)
        assert formatted["type"] == "AIMessage"
        assert formatted["tool_calls"][0]["name"] == "search"

    def test_formats_dict_message(self):
        utils = CheckpointUtils(conn_string="postgresql://fake")
        msg = {"type": "HumanMessage", "content": "hi", "timestamp": None}
        formatted = utils._format_message(msg, 1)
        assert formatted["type"] == "HumanMessage"
        assert formatted["content"] == "hi"

    def test_formats_unknown_message_type(self):
        utils = CheckpointUtils(conn_string="postgresql://fake")
        formatted = utils._format_message(12345, 2)
        assert formatted["type"] == "Unknown"
        assert formatted["content"] == "12345"


class TestGetTriageAnalysisDataConvenienceFunction:
    pytestmark = pytest.mark.asyncio

    async def test_delegates_to_checkpoint_utils(self):
        from src.server.utilities.checkpoint import get_triage_analysis_data

        with patch.object(
            CheckpointUtils,
            "get_triage_analysis_messages",
            new=AsyncMock(return_value={"thread_id": "t1"}),
        ):
            result = await get_triage_analysis_data("t1", conn_string="postgresql://fake")

        assert result == {"thread_id": "t1"}
