"""Unit tests for pure helper functions in the CodeTriagingAgent module.

These exercise repository-format validation and provider/workflow error
classification without instantiating CodeTriagingAgent itself (which would
otherwise construct a real LLM client).
"""

from types import SimpleNamespace

import pytest

from src.agents.code_triaging_agent.agent import (
    _extract_json_text_from_response,
    _is_infrastructure_error,
    _parse_repository,
    _raise_llm_infrastructure_error,
)


def test_parse_repository_valid():
    assert _parse_repository("owner/repo") == ("owner", "repo")


@pytest.mark.parametrize("bad_repo", ["no-slash", "owner/repo/extra", ""])
def test_parse_repository_invalid_format_raises(bad_repo):
    with pytest.raises(ValueError, match="Invalid repository format"):
        _parse_repository(bad_repo)


@pytest.mark.parametrize(
    "message,keywords,expected",
    [
        ("Rate limit exceeded", ["rate", "limit"], True),
        ("Totally unrelated error", ["rate", "limit"], False),
    ],
)
def test_is_infrastructure_error(message, keywords, expected):
    assert _is_infrastructure_error(Exception(message), keywords) is expected


def test_raise_llm_infrastructure_error_rate_limit():
    with pytest.raises(RuntimeError, match="rate limit exceeded"):
        _raise_llm_infrastructure_error(Exception("Rate limit hit"), "Error parser")


def test_raise_llm_infrastructure_error_auth():
    with pytest.raises(RuntimeError, match="authentication failed"):
        _raise_llm_infrastructure_error(Exception("Unauthorized request"), "Code analyzer")


def test_raise_llm_infrastructure_error_timeout():
    with pytest.raises(RuntimeError, match="service timeout"):
        _raise_llm_infrastructure_error(Exception("Request timed out"), "Code analyzer")


def test_raise_llm_infrastructure_error_generic():
    with pytest.raises(RuntimeError, match="Code analyzer failed: boom"):
        _raise_llm_infrastructure_error(Exception("boom"), "Code analyzer")


def test_extract_json_text_strips_plain_fence():
    response = SimpleNamespace(content='```\n{"a": 1}\n```')
    assert _extract_json_text_from_response(response) == '{"a": 1}'


def test_extract_json_text_strips_json_language_tag():
    response = SimpleNamespace(content='```json\n{"a": 1}\n```')
    assert _extract_json_text_from_response(response) == '{"a": 1}'


def test_extract_json_text_passthrough_without_fence():
    response = SimpleNamespace(content='{"a": 1}')
    assert _extract_json_text_from_response(response) == '{"a": 1}'
