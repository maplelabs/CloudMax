"""
Unit tests for OrchestratorWorkflow (LangGraph supervisor builder).

All specialist agents, LLM access, and langgraph_supervisor internals are
mocked so these tests run fully offline and deterministically.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.triage.workflows.orchestrator import OrchestratorWorkflow, HandoffDebugCallback
from src.triage.workflows.prompts import ORCHESTRATOR_PROMPT, ORCHESTRATOR_PROMPT_LEGACY_MARKDOWN


def _patch_common(diagnostic_enabled: bool, code_triage_config, incident_intelligence_enabled: bool = False):
    """Helper to patch all agent builders + supporting calls used by _async_init."""
    return (
        patch("src.triage.workflows.orchestrator.has_enabled_diagnostic_mcp_servers",
              new=AsyncMock(return_value=diagnostic_enabled)),
        patch("src.triage.workflows.orchestrator.get_code_triage_config",
              new=AsyncMock(return_value=code_triage_config)),
        patch("src.triage.workflows.orchestrator.is_incident_intelligence_enabled",
              new=AsyncMock(return_value=incident_intelligence_enabled)),
        patch("src.triage.workflows.orchestrator.get_primary_llm_async",
              new=AsyncMock(return_value=MagicMock())),
        patch("src.triage.workflows.orchestrator.KafkaObservabilityAgent.build",
              new=AsyncMock(return_value=MagicMock(name="kafka_agent"))),
        patch("src.triage.workflows.orchestrator.KubernetesObservabilityAgent.build",
              new=AsyncMock(return_value=MagicMock(name="k8s_agent"))),
        patch("src.triage.workflows.orchestrator.APMObservabilityAgent.build",
              new=AsyncMock(return_value=MagicMock(name="apm_agent"))),
        patch("src.triage.workflows.orchestrator.DatabaseObservabilityAgent.build",
              new=AsyncMock(return_value=MagicMock(name="db_agent"))),
        patch("src.triage.workflows.orchestrator.DiagnosticTestsAgent.build",
              new=AsyncMock(return_value=MagicMock(name="diagnostic_agent"))),
        patch("src.triage.workflows.orchestrator.CodeTriageAgent.build",
              new=AsyncMock(return_value=MagicMock(name="code_triage_agent"))),
    )


@pytest.mark.asyncio
async def test_build_excludes_diagnostic_and_code_triage_when_disabled():
    patches = _patch_common(diagnostic_enabled=False, code_triage_config=None)
    sentinel_graph = object()
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patches[9], \
         patch("src.triage.workflows.orchestrator.create_supervisor", return_value=sentinel_graph) as mock_supervisor:
        graph = await OrchestratorWorkflow.build()

    assert graph is sentinel_graph
    _, kwargs = mock_supervisor.call_args
    # 4 base agents only, no diagnostic or code-triage
    assert len(kwargs["agents"]) == 4


@pytest.mark.asyncio
async def test_build_includes_diagnostic_agent_when_enabled():
    patches = _patch_common(diagnostic_enabled=True, code_triage_config=None)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patches[9], \
         patch("src.triage.workflows.orchestrator.create_supervisor", return_value=object()) as mock_supervisor:
        await OrchestratorWorkflow.build()

    _, kwargs = mock_supervisor.call_args
    assert len(kwargs["agents"]) == 5


@pytest.mark.asyncio
async def test_build_includes_code_triage_agent_when_enabled():
    enabled_config = MagicMock(enabled=True, base_url="http://code-triage")
    patches = _patch_common(diagnostic_enabled=False, code_triage_config=enabled_config)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patches[9], \
         patch("src.triage.workflows.orchestrator.create_supervisor", return_value=object()) as mock_supervisor:
        await OrchestratorWorkflow.build()

    _, kwargs = mock_supervisor.call_args
    assert len(kwargs["agents"]) == 5
    tool_names = [t.name for t in kwargs["tools"]]
    assert "transfer_to_code_triage_agent" in tool_names or any(
        "code_triage" in name.lower() for name in tool_names
    )


@pytest.mark.asyncio
async def test_build_continues_when_code_triage_agent_init_fails():
    enabled_config = MagicMock(enabled=True, base_url="http://code-triage")
    patches = _patch_common(diagnostic_enabled=False, code_triage_config=enabled_config)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], \
         patch("src.triage.workflows.orchestrator.CodeTriageAgent.build",
               new=AsyncMock(side_effect=RuntimeError("init failed"))), \
         patch("src.triage.workflows.orchestrator.create_supervisor", return_value=object()) as mock_supervisor:
        await OrchestratorWorkflow.build()

    # Code triage agent failed to init -> excluded, only 4 base agents remain
    _, kwargs = mock_supervisor.call_args
    assert len(kwargs["agents"]) == 4


@pytest.mark.asyncio
async def test_build_tools_are_sorted_alphabetically_by_name():
    patches = _patch_common(diagnostic_enabled=False, code_triage_config=None)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patches[9], \
         patch("src.triage.workflows.orchestrator.create_supervisor", return_value=object()) as mock_supervisor:
        await OrchestratorWorkflow.build()

    _, kwargs = mock_supervisor.call_args
    tool_names = [t.name for t in kwargs["tools"]]
    assert tool_names == sorted(tool_names)


@pytest.mark.asyncio
async def test_build_uses_json_prompt_when_incident_intelligence_enabled():
    patches = _patch_common(diagnostic_enabled=False, code_triage_config=None,
                             incident_intelligence_enabled=True)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patches[9], \
         patch("src.triage.workflows.orchestrator.create_supervisor", return_value=object()) as mock_supervisor:
        await OrchestratorWorkflow.build()

    _, kwargs = mock_supervisor.call_args
    assert kwargs["prompt"] == ORCHESTRATOR_PROMPT
    assert kwargs["prompt"] != ORCHESTRATOR_PROMPT_LEGACY_MARKDOWN


@pytest.mark.asyncio
async def test_build_uses_legacy_markdown_prompt_when_incident_intelligence_disabled():
    patches = _patch_common(diagnostic_enabled=False, code_triage_config=None,
                             incident_intelligence_enabled=False)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patches[9], \
         patch("src.triage.workflows.orchestrator.create_supervisor", return_value=object()) as mock_supervisor:
        await OrchestratorWorkflow.build()

    _, kwargs = mock_supervisor.call_args
    assert kwargs["prompt"] == ORCHESTRATOR_PROMPT_LEGACY_MARKDOWN
    assert kwargs["prompt"] != ORCHESTRATOR_PROMPT


def test_handoff_debug_callback_methods_are_noop():
    callback = HandoffDebugCallback()
    # Should not raise regardless of inputs
    callback.on_tool_start(serialized={}, input_str="x", run_id="r1")
    callback.on_tool_end(output="done", run_id="r1")
