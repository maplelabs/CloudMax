"""
Unit tests for the input-validation branches of
src.server.utilities.config_validators.

These tests only exercise validation logic that returns before any network
or cloud SDK call is made (disabled connections, missing/invalid fields,
malformed URLs, missing mTLS material). No live MCP server, AWS Bedrock, or
Azure endpoint is contacted.
"""

import pytest

from src.server.utilities.config_validators import (
    validate_mcp_connection,
    validate_aws_bedrock_connection,
    validate_azure_anthropic_connection,
)

pytestmark = pytest.mark.asyncio


class TestValidateMcpConnection:
    async def test_disabled_connection_fails_fast(self):
        result = await validate_mcp_connection(
            system_name="Grafana", endpoint_url="http://host/mcp", enabled=False
        )
        assert result.success is False
        assert "disabled" in result.message

    async def test_missing_endpoint_url_fails(self):
        result = await validate_mcp_connection(system_name="Grafana", endpoint_url="", enabled=True)
        assert result.success is False
        assert "required" in result.message

    async def test_blank_endpoint_url_fails(self):
        result = await validate_mcp_connection(system_name="Grafana", endpoint_url="   ", enabled=True)
        assert result.success is False

    async def test_url_missing_scheme_or_host_fails(self):
        result = await validate_mcp_connection(system_name="Grafana", endpoint_url="not-a-url", enabled=True)
        assert result.success is False
        assert "Invalid URL format" in result.message

    async def test_unsupported_scheme_fails(self):
        result = await validate_mcp_connection(
            system_name="Grafana", endpoint_url="ftp://host/mcp", enabled=True
        )
        assert result.success is False
        assert "Invalid URL scheme" in result.message

    async def test_mtls_enabled_without_certs_fails(self):
        result = await validate_mcp_connection(
            system_name="Grafana",
            endpoint_url="https://host/mcp",
            enabled=True,
            mtls_enabled=True,
        )
        assert result.success is False
        assert "certificates are missing" in result.message

    async def test_mtls_enabled_with_partial_certs_fails(self):
        result = await validate_mcp_connection(
            system_name="Grafana",
            endpoint_url="https://host/mcp",
            enabled=True,
            mtls_enabled=True,
            ca_cert="ca-cert-content",
        )
        assert result.success is False
        assert "certificates are missing" in result.message

    async def test_response_time_is_recorded_on_early_failures(self):
        result = await validate_mcp_connection(system_name="Grafana", endpoint_url="", enabled=True)
        assert result.response_time_ms is not None
        assert result.response_time_ms >= 0


class TestValidateAwsBedrockConnection:
    async def test_missing_region_and_model_id_fails(self):
        result = await validate_aws_bedrock_connection(api_key="key", region="", model_id="")
        assert result.success is False
        assert "region" in result.message
        assert "model_id" in result.message

    async def test_missing_region_only_fails(self):
        result = await validate_aws_bedrock_connection(api_key="key", region="", model_id="claude-x")
        assert result.success is False
        assert "region" in result.message
        assert "model_id" not in result.message.split(":")[1]

    async def test_missing_model_id_only_fails(self):
        result = await validate_aws_bedrock_connection(api_key="key", region="us-east-1", model_id="")
        assert result.success is False
        assert "model_id" in result.message


class TestValidateAzureAnthropicConnection:
    async def test_all_fields_missing_fails(self):
        result = await validate_azure_anthropic_connection(endpoint_url="", api_key="", model_id="")
        assert result.success is False
        assert "endpoint_url" in result.message
        assert "api_key" in result.message
        assert "model_id" in result.message

    async def test_missing_api_key_only_fails(self):
        result = await validate_azure_anthropic_connection(
            endpoint_url="https://resource.services.ai.azure.com/anthropic/v1/messages",
            api_key="",
            model_id="claude-haiku-4-5",
        )
        assert result.success is False
        assert "api_key" in result.message
