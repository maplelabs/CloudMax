"""Unit tests for src.config.validate_config().

validate_config() is exercised directly against module attributes (patched
via monkeypatch) rather than by mutating real environment variables and
reloading the module, so these tests are fast, isolated, and require no
network access or real credentials.
"""

import pytest

from src import config


def test_validate_config_bedrock_success(monkeypatch):
    monkeypatch.setattr(config, "LLM_MODE", "AWS_BEDROCK")
    monkeypatch.setattr(config, "BEDROCK_API_KEY", "fake-key")
    monkeypatch.setattr(config, "GITHUB_TOKEN", "fake-token")

    assert config.validate_config() is True


def test_validate_config_bedrock_missing_api_key(monkeypatch):
    monkeypatch.setattr(config, "LLM_MODE", "AWS_BEDROCK")
    monkeypatch.setattr(config, "BEDROCK_API_KEY", "")
    monkeypatch.setattr(config, "GITHUB_TOKEN", "fake-token")

    with pytest.raises(ValueError, match="BEDROCK_API_KEY"):
        config.validate_config()


def test_validate_config_azure_success(monkeypatch):
    monkeypatch.setattr(config, "LLM_MODE", "AZURE_ANTHROPIC")
    monkeypatch.setattr(config, "AZURE_ANTHROPIC_ENDPOINT", "https://example.invalid")
    monkeypatch.setattr(config, "AZURE_ANTHROPIC_API_KEY", "fake-key")
    monkeypatch.setattr(config, "GITHUB_TOKEN", "fake-token")

    assert config.validate_config() is True


def test_validate_config_azure_missing_endpoint_and_key(monkeypatch):
    monkeypatch.setattr(config, "LLM_MODE", "AZURE_ANTHROPIC")
    monkeypatch.setattr(config, "AZURE_ANTHROPIC_ENDPOINT", "")
    monkeypatch.setattr(config, "AZURE_ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(config, "GITHUB_TOKEN", "fake-token")

    with pytest.raises(ValueError) as exc_info:
        config.validate_config()

    assert "AZURE_ANTHROPIC_ENDPOINT" in str(exc_info.value)
    assert "AZURE_ANTHROPIC_API_KEY" in str(exc_info.value)


def test_validate_config_invalid_llm_mode(monkeypatch):
    monkeypatch.setattr(config, "LLM_MODE", "NOT_A_REAL_MODE")
    monkeypatch.setattr(config, "GITHUB_TOKEN", "fake-token")

    with pytest.raises(ValueError, match="Invalid LLM_MODE"):
        config.validate_config()


def test_validate_config_missing_github_token(monkeypatch):
    monkeypatch.setattr(config, "LLM_MODE", "AWS_BEDROCK")
    monkeypatch.setattr(config, "BEDROCK_API_KEY", "fake-key")
    monkeypatch.setattr(config, "GITHUB_TOKEN", "")

    with pytest.raises(ValueError, match="GITHUB_TOKEN"):
        config.validate_config()
