"""Unit tests for src.mcp_tools: GitHub MCP integration and error handling.

All network/MCP/AWS calls are mocked (via respx for HTTP and via a fake
"tool" object for the MCP client), so these tests run fully offline.
"""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from langchain_core.tools.base import ToolException

from src import mcp_tools


# ---------------------------------------------------------------------------
# Pure helper functions
# ---------------------------------------------------------------------------

def test_is_status_message_detects_download_status():
    assert mcp_tools._is_status_message("successfully downloaded text file (SHA: abc123)")


def test_is_status_message_detects_search_result():
    assert mcp_tools._is_status_message("Resolved potential matches... matching files: ['a.py']")


def test_is_status_message_false_for_code():
    assert not mcp_tools._is_status_message("def hello():\n    print('world')")


def test_extract_path_from_search_result_returns_first_file():
    text = 'Resolved potential matches... matching files: ["src/a.py", "src/b.py"]'
    assert mcp_tools._extract_path_from_search_result(text) == "src/a.py"


def test_extract_path_from_search_result_returns_none_without_match():
    assert mcp_tools._extract_path_from_search_result("no matches here") is None


def test_extract_path_from_search_result_returns_none_on_bad_json():
    assert mcp_tools._extract_path_from_search_result("matching files: [not json]") is None


def test_extract_relevant_lines_bounds_and_metadata():
    content = "\n".join(f"line{i}" for i in range(1, 101))
    extracted, meta = mcp_tools.extract_relevant_lines(content, line_number=50, context_lines=5)

    assert "line50" in extracted
    assert meta["total_lines"] == 100
    assert meta["line_range"] == "45-55"
    assert meta["error_line"] == 50


# ---------------------------------------------------------------------------
# validate_github_repository (mocked HTTP via respx)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_validate_github_repository_success():
    respx.get("https://api.github.com/repos/owner/repo").mock(
        return_value=httpx.Response(200, json={})
    )

    ok, err = await mcp_tools.validate_github_repository("owner", "repo", "fake-token")

    assert ok is True
    assert err is None


@pytest.mark.asyncio
@respx.mock
async def test_validate_github_repository_not_found():
    respx.get("https://api.github.com/repos/owner/repo").mock(
        return_value=httpx.Response(404)
    )

    ok, err = await mcp_tools.validate_github_repository("owner", "repo", "fake-token")

    assert ok is False
    assert "not found" in err


@pytest.mark.asyncio
@respx.mock
async def test_validate_github_repository_bad_token():
    respx.get("https://api.github.com/repos/owner/repo").mock(
        return_value=httpx.Response(401)
    )

    ok, err = await mcp_tools.validate_github_repository("owner", "repo", "bad-token")

    assert ok is False
    assert "invalid or expired" in err


@pytest.mark.asyncio
@respx.mock
async def test_validate_github_repository_network_error():
    respx.get("https://api.github.com/repos/owner/repo").mock(
        side_effect=httpx.ConnectError("boom")
    )

    ok, err = await mcp_tools.validate_github_repository("owner", "repo", "fake-token")

    assert ok is False
    assert "Failed to validate repository" in err


# ---------------------------------------------------------------------------
# GitHubMCPTools.get_file_contents (mocked MCP tool, no real client)
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_mcp_tools_class_state():
    """Ensure GitHubMCPTools class-level cache doesn't leak between tests."""
    mcp_tools.GitHubMCPTools._client = None
    mcp_tools.GitHubMCPTools._tools_loaded = False
    mcp_tools.GitHubMCPTools._get_file_tool = None
    yield
    mcp_tools.GitHubMCPTools._client = None
    mcp_tools.GitHubMCPTools._tools_loaded = False
    mcp_tools.GitHubMCPTools._get_file_tool = None


def make_tools_with_fake_tool(ainvoke_result=None, ainvoke_side_effect=None):
    """Build a GitHubMCPTools instance whose MCP client/tool are pre-stubbed."""
    mcp_tools.GitHubMCPTools._client = object()  # truthy sentinel, skips real client creation
    fake_tool = AsyncMock()
    if ainvoke_side_effect is not None:
        fake_tool.ainvoke.side_effect = ainvoke_side_effect
    else:
        fake_tool.ainvoke.return_value = ainvoke_result
    mcp_tools.GitHubMCPTools._tools_loaded = True
    mcp_tools.GitHubMCPTools._get_file_tool = fake_tool
    return mcp_tools.GitHubMCPTools()


@pytest.mark.asyncio
async def test_get_file_contents_tool_not_initialized(monkeypatch):
    tools = make_tools_with_fake_tool()
    mcp_tools.GitHubMCPTools._get_file_tool = None
    # Bypass real tool discovery (which would try to hit a live MCP server)
    # so we can exercise the "tool is still None" guard in get_file_contents.
    monkeypatch.setattr(
        mcp_tools.GitHubMCPTools, "_ensure_tools_loaded", AsyncMock(return_value=None)
    )

    with pytest.raises(mcp_tools.MCPToolNotInitializedError):
        await tools.get_file_contents("owner", "repo", "a.py")


@pytest.mark.asyncio
async def test_get_file_contents_returns_string_content():
    tools = make_tools_with_fake_tool(ainvoke_result="def foo():\n    pass")
    result = await tools.get_file_contents("owner", "repo", "a.py")
    assert result == "def foo():\n    pass"


@pytest.mark.asyncio
async def test_get_file_contents_not_found_via_tool_exception():
    tools = make_tools_with_fake_tool(
        ainvoke_side_effect=ToolException("file does not exist")
    )
    result = await tools.get_file_contents("owner", "repo", "missing.py")
    assert result is None


@pytest.mark.asyncio
async def test_get_file_contents_auth_error_via_tool_exception():
    tools = make_tools_with_fake_tool(ainvoke_side_effect=ToolException("forbidden"))
    with pytest.raises(mcp_tools.MCPAuthenticationError):
        await tools.get_file_contents("owner", "repo", "a.py")


@pytest.mark.asyncio
async def test_get_file_contents_rate_limited_via_tool_exception():
    tools = make_tools_with_fake_tool(ainvoke_side_effect=ToolException("rate limit exceeded"))
    with pytest.raises(mcp_tools.MCPHTTPError) as exc_info:
        await tools.get_file_contents("owner", "repo", "a.py")
    assert exc_info.value.status_code == 429


@pytest.mark.asyncio
async def test_get_file_contents_timeout():
    tools = make_tools_with_fake_tool(ainvoke_side_effect=asyncio.TimeoutError)
    with pytest.raises(mcp_tools.MCPTimeoutError):
        await tools.get_file_contents("owner", "repo", "a.py")


@pytest.mark.asyncio
async def test_get_file_contents_http_status_error_404_returns_none():
    request = httpx.Request("GET", "https://example.invalid")
    response = httpx.Response(404, request=request)
    tools = make_tools_with_fake_tool(
        ainvoke_side_effect=httpx.HTTPStatusError("not found", request=request, response=response)
    )
    result = await tools.get_file_contents("owner", "repo", "a.py")
    assert result is None


@pytest.mark.asyncio
async def test_get_file_contents_http_status_error_403_raises_auth_error():
    request = httpx.Request("GET", "https://example.invalid")
    response = httpx.Response(403, request=request)
    tools = make_tools_with_fake_tool(
        ainvoke_side_effect=httpx.HTTPStatusError("forbidden", request=request, response=response)
    )
    with pytest.raises(mcp_tools.MCPAuthenticationError):
        await tools.get_file_contents("owner", "repo", "a.py")


@pytest.mark.asyncio
async def test_get_file_contents_http_status_error_500_raises_http_error():
    request = httpx.Request("GET", "https://example.invalid")
    response = httpx.Response(500, request=request)
    tools = make_tools_with_fake_tool(
        ainvoke_side_effect=httpx.HTTPStatusError("server error", request=request, response=response)
    )
    with pytest.raises(mcp_tools.MCPHTTPError) as exc_info:
        await tools.get_file_contents("owner", "repo", "a.py")
    assert exc_info.value.status_code == 500
