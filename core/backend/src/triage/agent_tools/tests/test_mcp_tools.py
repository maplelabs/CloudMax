"""
Unit tests for src/triage/agent_tools/mcp_tools.py

External boundaries mocked:
- os.environ / os.getenv
- src.server.utilities.config.should_use_database_config / load_config_from_db
- ssl.create_default_context / tempfile (for SSL context creation)
"""

import ssl
from unittest.mock import patch, MagicMock

import pytest

from src.server.models.api.enums import ObservabilitySystem
from src.triage.agent_tools.mcp_tools import (
    get_required_env_var,
    create_httpx_client_factory,
    get_mcp_connection,
    get_diagnostic_mcp_connections,
)


class TestGetRequiredEnvVar:
    def test_returns_value_when_set(self, monkeypatch):
        monkeypatch.setenv("MY_VAR", "hello")
        assert get_required_env_var("MY_VAR") == "hello"

    def test_raises_when_missing(self, monkeypatch):
        monkeypatch.delenv("MISSING_VAR", raising=False)
        with pytest.raises(ValueError, match="MISSING_VAR"):
            get_required_env_var("MISSING_VAR")

    def test_raises_when_empty_string(self, monkeypatch):
        monkeypatch.setenv("EMPTY_VAR", "")
        with pytest.raises(ValueError, match="EMPTY_VAR"):
            get_required_env_var("EMPTY_VAR")


class TestCreateHttpxClientFactory:
    def test_factory_without_certs_creates_plain_client(self):
        factory = create_httpx_client_factory()
        assert factory._mtls_temp_files == []
        assert factory._ssl_context is None
        client = factory()
        import httpx
        assert isinstance(client, httpx.AsyncClient)

    def test_factory_with_certs_creates_ssl_context(self):
        with patch("src.triage.agent_tools.mcp_tools.create_ssl_context") as mock_create_ssl:
            mock_ctx = MagicMock(spec=ssl.SSLContext)
            mock_create_ssl.return_value = (mock_ctx, ["/tmp/a", "/tmp/b", "/tmp/c"])

            factory = create_httpx_client_factory(
                ca_cert="CA", client_cert="CERT", client_key="KEY"
            )
            assert factory._ssl_context is mock_ctx
            assert factory._mtls_temp_files == ["/tmp/a", "/tmp/b", "/tmp/c"]

            client = factory()
            assert client._mtls_temp_files == ["/tmp/a", "/tmp/b", "/tmp/c"]


class TestGetMcpConnectionEnvMode:
    @pytest.mark.asyncio
    async def test_uses_env_var_when_config_db_disabled(self, monkeypatch):
        monkeypatch.setenv("GRAFANA_MCP_URL", "https://grafana.example.com")
        with patch(
            "src.triage.agent_tools.mcp_tools.should_use_database_config",
            return_value=False,
        ):
            connection = await get_mcp_connection(ObservabilitySystem.GRAFANA)
            assert connection["url"] == "https://grafana.example.com"

    @pytest.mark.asyncio
    async def test_raises_when_env_var_missing(self, monkeypatch):
        monkeypatch.delenv("JAEGER_MCP_URL", raising=False)
        with patch(
            "src.triage.agent_tools.mcp_tools.should_use_database_config",
            return_value=False,
        ):
            with pytest.raises(ValueError, match="JAEGER_MCP_URL"):
                await get_mcp_connection(ObservabilitySystem.JAEGER)


class TestGetMcpConnectionDbMode:
    @pytest.mark.asyncio
    async def test_raises_when_no_config_found(self):
        with patch(
            "src.triage.agent_tools.mcp_tools.should_use_database_config",
            return_value=True,
        ), patch(
            "src.triage.agent_tools.mcp_tools.load_config_from_db",
            return_value=None,
        ):
            with pytest.raises(ValueError, match="CONFIG_DB=true"):
                await get_mcp_connection(ObservabilitySystem.GRAFANA)

    @pytest.mark.asyncio
    async def test_raises_when_system_url_missing_in_db_config(self):
        with patch(
            "src.triage.agent_tools.mcp_tools.should_use_database_config",
            return_value=True,
        ), patch(
            "src.triage.agent_tools.mcp_tools.load_config_from_db",
            return_value={"mcp": {"connections": []}},
        ):
            with pytest.raises(ValueError, match="Grafana"):
                await get_mcp_connection(ObservabilitySystem.GRAFANA)

    @pytest.mark.asyncio
    async def test_uses_db_config_url_when_present(self):
        db_config = {
            "mcp": {
                "grafana_url": "https://grafana.db.example.com",
                "connections": [],
            }
        }
        with patch(
            "src.triage.agent_tools.mcp_tools.should_use_database_config",
            return_value=True,
        ), patch(
            "src.triage.agent_tools.mcp_tools.load_config_from_db",
            return_value=db_config,
        ):
            connection = await get_mcp_connection(ObservabilitySystem.GRAFANA)
            assert connection["url"] == "https://grafana.db.example.com"


class TestGetDiagnosticMcpConnections:
    @pytest.mark.asyncio
    async def test_env_mode_returns_single_connection(self, monkeypatch):
        monkeypatch.setenv("CONFIG_DB", "false")
        monkeypatch.setenv("DIAGNOSTIC_MCP_URL", "https://diag.example.com")
        connections = await get_diagnostic_mcp_connections()
        assert "Diagnostic" in connections
        assert connections["Diagnostic"]["url"] == "https://diag.example.com"

    @pytest.mark.asyncio
    async def test_env_mode_returns_empty_when_no_url(self, monkeypatch):
        monkeypatch.setenv("CONFIG_DB", "false")
        monkeypatch.delenv("DIAGNOSTIC_MCP_URL", raising=False)
        connections = await get_diagnostic_mcp_connections()
        assert connections == {}

    @pytest.mark.asyncio
    async def test_db_mode_skips_disabled_servers(self, monkeypatch):
        monkeypatch.setenv("CONFIG_DB", "true")
        db_config = {
            "diagnostic_mcp": {
                "servers": [
                    {"name": "srv1", "endpoint_url": "https://srv1", "enabled": False},
                    {"name": "srv2", "endpoint_url": "https://srv2", "enabled": True},
                ]
            }
        }
        with patch(
            "src.server.utilities.config.load_config_from_db",
            return_value=db_config,
        ):
            connections = await get_diagnostic_mcp_connections()
        assert "srv1" not in connections
        assert "srv2" in connections

    @pytest.mark.asyncio
    async def test_db_mode_returns_empty_when_no_config(self, monkeypatch):
        monkeypatch.setenv("CONFIG_DB", "true")
        with patch(
            "src.server.utilities.config.load_config_from_db",
            return_value=None,
        ):
            connections = await get_diagnostic_mcp_connections()
        assert connections == {}
