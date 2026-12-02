"""
Unit tests for AbstractAgent base class.

Covers: tool loading/sorting, blacklist filtering, diagnostic MCP whitelist,
generic MCP config loading branches, and caching middleware selection.
All external dependencies (DB config loader, MCP connection helpers,
LLM manager) are mocked.
"""
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.tools import tool

from src.server.models.api.enums import ObservabilitySystem
from src.triage.agents.abstract_agent import AbstractAgent


@tool
def dummy_tool_b() -> str:
    """B tool."""
    return "b"


@tool
def dummy_tool_a() -> str:
    """A tool."""
    return "a"


class ConcreteAgent(AbstractAgent):
    """Minimal concrete implementation for testing the abstract base."""

    async def get_mcp_config(self) -> Dict[str, Any]:
        return await self._get_generic_mcp_config()

    def get_prompt(self) -> str:
        return "You are a test agent."

    def get_tools_needed(self) -> List:
        return [dummy_tool_b, dummy_tool_a]

    def get_agent_name(self) -> str:
        return "ConcreteAgent"


class DiagnosticAgent(ConcreteAgent):
    """Agent name that is whitelisted for diagnostic MCP support."""

    def get_agent_name(self) -> str:
        return "DiagnosticAgent"


def test_get_blacklisted_tools_returns_nonempty_list():
    blacklisted = AbstractAgent.get_blacklisted_tools()
    assert "Grafana__get_dashboard_by_uid" in blacklisted
    assert isinstance(blacklisted, list)


def test_supports_diagnostic_mcp_default_false():
    agent = ConcreteAgent()
    assert agent.supports_diagnostic_mcp() is False


def test_supports_diagnostic_mcp_whitelisted_true():
    agent = DiagnosticAgent()
    assert agent.supports_diagnostic_mcp() is True


def test_get_supported_observability_systems_default_all():
    agent = ConcreteAgent()
    systems = agent.get_supported_observability_systems()
    assert set(systems) == set(ObservabilitySystem)


@pytest.mark.asyncio
async def test_filter_blacklisted_tools_removes_blacklisted():
    agent = ConcreteAgent()
    good_tool = MagicMock()
    good_tool.name = "some_allowed_tool"
    bad_tool = MagicMock()
    bad_tool.name = "Grafana__get_dashboard_by_uid"

    filtered = await agent._filter_blacklisted_tools([good_tool, bad_tool])

    assert good_tool in filtered
    assert bad_tool not in filtered


@pytest.mark.asyncio
async def test_filter_blacklisted_tools_handles_exception_returns_original():
    agent = ConcreteAgent()
    broken_tool = MagicMock()
    # Accessing .name raises to force the except branch
    type(broken_tool).name = property(lambda self: (_ for _ in ()).throw(RuntimeError("boom")))

    tools = [broken_tool]
    result = await agent._filter_blacklisted_tools(tools)

    assert result == tools


@pytest.mark.asyncio
async def test_load_tools_combines_and_sorts_agent_and_mcp_tools():
    agent = ConcreteAgent()
    mcp_tool = MagicMock()
    mcp_tool.name = "aaa_mcp_tool"

    with patch.object(agent, "get_mcp_tools", new=AsyncMock(return_value=[mcp_tool])):
        await agent.load_tools()

    names = [t.name for t in agent.tools]
    assert names == sorted(names)
    assert "aaa_mcp_tool" in names
    assert "dummy_tool_a" in names
    assert "dummy_tool_b" in names


@pytest.mark.asyncio
async def test_get_generic_mcp_config_returns_empty_when_no_db_config():
    agent = ConcreteAgent()
    with patch("src.server.utilities.config.load_config_from_db", new=AsyncMock(return_value=None)):
        config = await agent._get_generic_mcp_config()
    assert config == {}


@pytest.mark.asyncio
async def test_get_generic_mcp_config_loads_enabled_supported_system():
    agent = ConcreteAgent()
    db_config = {
        "mcp": {
            "connections": [
                {"system": ObservabilitySystem.GRAFANA.value, "enabled": True},
                {"system": ObservabilitySystem.JAEGER.value, "enabled": False},
            ]
        }
    }
    with patch("src.server.utilities.config.load_config_from_db", new=AsyncMock(return_value=db_config)), \
         patch("src.triage.agent_tools.mcp_tools.get_grafana_mcp_connection",
               new=AsyncMock(return_value={"url": "https://grafana"})) as mock_grafana:
        config = await agent._get_generic_mcp_config()

    assert config["Grafana"] == {"url": "https://grafana"}
    assert "Jaeger" not in config
    mock_grafana.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_generic_mcp_config_raises_on_connection_error():
    agent = ConcreteAgent()
    db_config = {
        "mcp": {"connections": [{"system": ObservabilitySystem.GRAFANA.value, "enabled": True}]}
    }
    with patch("src.server.utilities.config.load_config_from_db", new=AsyncMock(return_value=db_config)), \
         patch("src.triage.agent_tools.mcp_tools.get_grafana_mcp_connection",
               new=AsyncMock(side_effect=RuntimeError("conn failed"))):
        with pytest.raises(RuntimeError, match="conn failed"):
            await agent._get_generic_mcp_config()


@pytest.mark.asyncio
async def test_get_generic_mcp_config_loads_diagnostic_servers_for_whitelisted_agent():
    agent = DiagnosticAgent()
    db_config = {"diagnostic_mcp": {"enabled": True}}
    with patch("src.server.utilities.config.load_config_from_db", new=AsyncMock(return_value=db_config)), \
         patch("src.triage.agent_tools.mcp_tools.get_diagnostic_mcp_connections",
               new=AsyncMock(return_value={"Diagnostic": {"url": "https://diag"}})) as mock_diag:
        config = await agent._get_generic_mcp_config()

    assert config["Diagnostic"] == {"url": "https://diag"}
    mock_diag.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_generic_mcp_config_skips_diagnostic_for_non_whitelisted_agent():
    agent = ConcreteAgent()
    db_config = {"diagnostic_mcp": {"enabled": True}}
    with patch("src.server.utilities.config.load_config_from_db", new=AsyncMock(return_value=db_config)), \
         patch("src.triage.agent_tools.mcp_tools.get_diagnostic_mcp_connections",
               new=AsyncMock(return_value={"Diagnostic": {}})) as mock_diag:
        config = await agent._get_generic_mcp_config()

    assert config == {}
    mock_diag.assert_not_called()


def test_get_caching_middleware_returns_none_when_no_llm_mode():
    agent = ConcreteAgent()
    assert agent._get_caching_middleware() is None


def test_get_caching_middleware_delegates_to_llm_manager():
    agent = ConcreteAgent()
    agent.llm_mode = "bedrock"
    sentinel_middleware = object()
    with patch("src.server.utilities.llm_manager.get_prompt_caching_middleware",
               return_value=sentinel_middleware) as mock_get:
        middleware = agent._get_caching_middleware()

    assert middleware is sentinel_middleware
    mock_get.assert_called_once_with("bedrock")


@pytest.mark.asyncio
async def test_get_mcp_tools_returns_empty_when_no_config():
    agent = ConcreteAgent()
    with patch.object(agent, "get_mcp_config", new=AsyncMock(return_value={})):
        tools = await agent.get_mcp_tools()
    assert tools == []


@pytest.mark.asyncio
async def test_get_mcp_tools_fetches_and_filters_from_client():
    agent = ConcreteAgent()
    good_tool = MagicMock()
    good_tool.name = "allowed_tool"

    mock_client = MagicMock()
    mock_client.get_tools = AsyncMock(return_value=[good_tool])

    with patch.object(agent, "get_mcp_config", new=AsyncMock(return_value={"Grafana": {"url": "x"}})), \
         patch("src.triage.agents.abstract_agent.MultiServerMCPClient", return_value=mock_client):
        tools = await agent.get_mcp_tools()

    assert tools == [good_tool]
    mock_client.get_tools.assert_awaited_once_with(namespaced_tools=True)


@pytest.mark.asyncio
async def test_async_init_sets_llm_and_loads_tools():
    agent = ConcreteAgent()
    mock_llm = MagicMock()
    mock_llm_manager = MagicMock()
    mock_llm_manager.llm_mode = "openai"

    with patch("src.triage.agents.abstract_agent.get_primary_llm_async", new=AsyncMock(return_value=mock_llm)), \
         patch("src.triage.agents.abstract_agent.should_use_database_config", return_value=False), \
         patch("src.triage.agents.abstract_agent.LLMManager", return_value=mock_llm_manager), \
         patch.object(agent, "get_mcp_tools", new=AsyncMock(return_value=[])):
        await agent._async_init()

    assert agent.llm is mock_llm
    assert agent.llm_mode == "openai"
    assert len(agent.tools) == 2


def test_create_state_graph_builds_agent_graph():
    agent = ConcreteAgent()
    agent.llm = MagicMock()
    agent.tools = [dummy_tool_a]

    sentinel_graph = object()
    with patch("src.triage.agents.abstract_agent.create_agent", return_value=sentinel_graph) as mock_create:
        graph = agent._create_state_graph()

    assert graph is sentinel_graph
    _, kwargs = mock_create.call_args
    assert kwargs["name"] == "ConcreteAgent"
    assert kwargs["system_prompt"] == "You are a test agent."
    # ToonFormatter + tool error handler middleware always present (no caching since llm_mode unset)
    assert len(kwargs["middleware"]) == 2
