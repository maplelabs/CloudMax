"""Unit tests for src/middleware/opa_middleware.py.

All OPA HTTP calls go through a mocked httpx.AsyncClient: no live OPA
server is required or contacted.
"""
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from src.middleware.opa_middleware import (
    OPAAuthorizationError,
    OPAAuthorizationMiddleware,
    OPAClient,
)


class _FakeResponse:
    def __init__(self, result, status_code=200):
        self._result = result
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("error", request=MagicMock(), response=self)

    def json(self):
        return {"result": self._result}


def _patch_async_client(monkeypatch, response=None, side_effect=None):
    fake_client = AsyncMock()
    if side_effect is not None:
        fake_client.post.side_effect = side_effect
    else:
        fake_client.post.return_value = response
    fake_client.__aenter__.return_value = fake_client
    fake_client.__aexit__.return_value = False
    monkeypatch.setattr(httpx, "AsyncClient", MagicMock(return_value=fake_client))
    return fake_client


@pytest.mark.asyncio
async def test_opa_client_authorize_allowed(monkeypatch):
    _patch_async_client(monkeypatch, response=_FakeResponse(result=True))
    client = OPAClient(opa_url="http://opa.local:8181")

    allowed = await client.authorize("client-1", tool="db_check_access_tool")

    assert allowed is True


@pytest.mark.asyncio
async def test_opa_client_authorize_denied(monkeypatch):
    _patch_async_client(monkeypatch, response=_FakeResponse(result=False))
    client = OPAClient()

    allowed = await client.authorize("client-1", tool="db_check_access_tool")

    assert allowed is False


@pytest.mark.asyncio
async def test_opa_client_authorize_defaults_to_deny_on_network_error(monkeypatch):
    _patch_async_client(monkeypatch, side_effect=httpx.ConnectError("refused"))
    client = OPAClient()

    allowed = await client.authorize("client-1", tool="db_check_access_tool")

    assert allowed is False


@pytest.mark.asyncio
async def test_opa_client_authorize_defaults_to_deny_on_http_error(monkeypatch):
    _patch_async_client(monkeypatch, response=_FakeResponse(result=True, status_code=500))
    client = OPAClient()

    allowed = await client.authorize("client-1", tool="db_check_access_tool")

    assert allowed is False


def test_opa_authorization_error_message():
    err = OPAAuthorizationError(client_id="c1", tool="my_tool")
    assert "c1" in str(err)
    assert "my_tool" in str(err)


@pytest.mark.asyncio
async def test_middleware_on_call_tool_denies_and_raises(monkeypatch):
    middleware = OPAAuthorizationMiddleware(opa_url="http://opa.local:8181")
    monkeypatch.setattr(middleware, "_extract_client_id", MagicMock(return_value="client-x"))
    monkeypatch.setattr(middleware.opa_client, "authorize", AsyncMock(return_value=False))

    context = MagicMock()
    context.message.name = "db_check_access_tool"
    context.message.arguments = {}
    call_next = AsyncMock()

    with pytest.raises(OPAAuthorizationError):
        await middleware.on_call_tool(context, call_next)

    call_next.assert_not_called()


@pytest.mark.asyncio
async def test_middleware_on_call_tool_allows_and_calls_next(monkeypatch):
    middleware = OPAAuthorizationMiddleware(opa_url="http://opa.local:8181")
    monkeypatch.setattr(middleware, "_extract_client_id", MagicMock(return_value="client-x"))
    monkeypatch.setattr(middleware.opa_client, "authorize", AsyncMock(return_value=True))

    context = MagicMock()
    context.message.name = "db_check_access_tool"
    context.message.arguments = {}
    call_next = AsyncMock(return_value="tool-result")

    result = await middleware.on_call_tool(context, call_next)

    assert result == "tool-result"
    call_next.assert_called_once_with(context)


def test_extract_client_id_falls_back_to_unknown_header_set(monkeypatch):
    middleware = OPAAuthorizationMiddleware(opa_url="http://opa.local:8181")
    fake_request = MagicMock()
    fake_request.headers = {"x-client-id": "manual-client"}
    monkeypatch.setattr(
        "src.middleware.opa_middleware.get_http_request", lambda: fake_request
    )

    client_id = middleware._extract_client_id()

    assert client_id == "manual-client"


def test_extract_client_id_parses_cn_from_dn_header(monkeypatch):
    middleware = OPAAuthorizationMiddleware(opa_url="http://opa.local:8181")
    fake_request = MagicMock()
    fake_request.headers = {"x-ssl-client-s-dn": "CN=mcp-client,OU=Dev,O=Org"}
    monkeypatch.setattr(
        "src.middleware.opa_middleware.get_http_request", lambda: fake_request
    )

    client_id = middleware._extract_client_id()

    assert client_id == "mcp-client"


def test_extract_client_id_returns_none_when_no_request(monkeypatch):
    middleware = OPAAuthorizationMiddleware(opa_url="http://opa.local:8181")
    monkeypatch.setattr(
        "src.middleware.opa_middleware.get_http_request",
        MagicMock(side_effect=RuntimeError("no request context")),
    )

    assert middleware._extract_client_id() is None
