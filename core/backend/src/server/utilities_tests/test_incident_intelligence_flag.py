"""
Unit tests for the incident_intelligence_enabled feature flag (Phase 1).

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
async def test_incident_intelligence_enabled_true_when_flag_present():
    with patch.object(config_module, "async_db_session", return_value=AsyncSessionCtx()), \
         patch.object(config_module, "get_app_config", new=AsyncMock(return_value={"incident_intelligence_enabled": True})):
        assert await config_module.is_incident_intelligence_enabled() is True


@pytest.mark.asyncio
async def test_incident_intelligence_enabled_false_when_disabled_in_config():
    with patch.object(config_module, "async_db_session", return_value=AsyncSessionCtx()), \
         patch.object(config_module, "get_app_config", new=AsyncMock(return_value={"incident_intelligence_enabled": False})):
        assert await config_module.is_incident_intelligence_enabled() is False


@pytest.mark.asyncio
async def test_incident_intelligence_enabled_defaults_false_when_key_missing():
    # Unlike remediation_generation_enabled (defaults True when the key is missing,
    # e.g. a pre-Phase-1 DB row), this flag defaults to False on a fresh/old DB --
    # it's a brand-new, unreviewed opt-in, not an established feature being extended.
    with patch.object(config_module, "async_db_session", return_value=AsyncSessionCtx()), \
         patch.object(config_module, "get_app_config", new=AsyncMock(return_value={})):
        assert await config_module.is_incident_intelligence_enabled() is False


@pytest.mark.asyncio
async def test_incident_intelligence_enabled_defaults_false_on_error():
    # Fails CLOSED, same reasoning as remediation_generation_enabled: this flag
    # gates a real LLM call (similarity-context embedding + proposal generation),
    # so a DB read failure should never silently enable it.
    with patch.object(config_module, "async_db_session", side_effect=RuntimeError("db down")):
        assert await config_module.is_incident_intelligence_enabled() is False
