"""
Unit tests for the remediation_generation_enabled feature flag (Phase 3).

Mocks async_db_session/get_app_config so these run fully offline, mirroring
the style used for other is_*_enabled() helpers' tests in this package.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.utilities import config as config_module


class AsyncSessionCtx:
    """Minimal async context manager wrapping a mock session."""

    async def __aenter__(self):
        return MagicMock()

    async def __aexit__(self, *args):
        return False


@pytest.mark.asyncio
async def test_remediation_generation_enabled_defaults_true_when_flag_present():
    with patch.object(config_module, "async_db_session", return_value=AsyncSessionCtx()), \
         patch.object(config_module, "get_app_config", new=AsyncMock(return_value={"remediation_generation_enabled": True})):
        assert await config_module.is_remediation_generation_enabled() is True


@pytest.mark.asyncio
async def test_remediation_generation_enabled_false_when_disabled_in_config():
    with patch.object(config_module, "async_db_session", return_value=AsyncSessionCtx()), \
         patch.object(config_module, "get_app_config", new=AsyncMock(return_value={"remediation_generation_enabled": False})):
        assert await config_module.is_remediation_generation_enabled() is False


@pytest.mark.asyncio
async def test_remediation_generation_enabled_defaults_true_when_key_missing():
    with patch.object(config_module, "async_db_session", return_value=AsyncSessionCtx()), \
         patch.object(config_module, "get_app_config", new=AsyncMock(return_value={})):
        assert await config_module.is_remediation_generation_enabled() is True


@pytest.mark.asyncio
async def test_remediation_generation_enabled_defaults_false_on_error():
    # Fails CLOSED (unlike alert_grouping's own default): this flag gates a real LLM
    # call with real $ cost, so a DB read failure should never silently keep spending
    # money on a flag we couldn't actually check.
    with patch.object(config_module, "async_db_session", side_effect=RuntimeError("db down")):
        assert await config_module.is_remediation_generation_enabled() is False
