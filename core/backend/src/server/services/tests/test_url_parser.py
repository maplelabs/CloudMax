"""
Unit tests for Confluence URL parsing utilities (src.server.services.confluence.url_parser).
"""
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from src.server.services.confluence.url_parser import (
    extract_page_id_from_url,
    _extract_page_id_from_path,
    _escape_cql_value,
    _perform_page_lookup,
)

pytestmark = pytest.mark.asyncio


class TestExtractPageIdFromUrl:
    async def test_raises_on_empty_url(self):
        with pytest.raises(HTTPException) as exc:
            await extract_page_id_from_url("", client=MagicMock())
        assert exc.value.status_code == 400

    async def test_returns_digit_url_directly(self):
        result = await extract_page_id_from_url("12345", client=MagicMock())
        assert result == "12345"

    async def test_extracts_from_pages_path(self):
        url = "https://confluence.example.com/wiki/pages/98765"
        result = await extract_page_id_from_url(url, client=MagicMock())
        assert result == "98765"

    async def test_extracts_from_spaces_pages_path(self):
        url = "https://confluence.example.com/wiki/spaces/SRE/pages/55555/Some+Title"
        result = await extract_page_id_from_url(url, client=MagicMock())
        assert result == "55555"

    async def test_extracts_from_display_url_via_lookup(self):
        url = "https://confluence.example.com/display/SRE/My+Runbook"
        mock_client = MagicMock()
        mock_client.cql.return_value = {"results": [{"id": "777"}]}

        result = await extract_page_id_from_url(url, client=mock_client)
        assert result == "777"
        mock_client.cql.assert_called_once()

    async def test_raises_400_for_unparseable_path(self):
        url = "https://confluence.example.com/unknown/format"
        with pytest.raises(HTTPException) as exc:
            await extract_page_id_from_url(url, client=MagicMock())
        assert exc.value.status_code == 400

    async def test_wraps_unexpected_exceptions_as_400(self):
        with patch(
            "src.server.services.confluence.url_parser.urlparse",
            side_effect=ValueError("boom"),
        ):
            with pytest.raises(HTTPException) as exc:
                await extract_page_id_from_url("https://x/pages/1", client=MagicMock())
        assert exc.value.status_code == 400
        assert "Invalid Confluence URL" in exc.value.detail


class TestExtractPageIdFromPath:
    def test_matches_pages_pattern(self):
        assert _extract_page_id_from_path("/wiki/pages/42") == "42"

    def test_matches_spaces_pages_pattern(self):
        assert _extract_page_id_from_path("/wiki/spaces/ABC/pages/99/Title") == "99"

    def test_returns_none_when_no_match(self):
        assert _extract_page_id_from_path("/wiki/display/ABC/Title") is None


class TestEscapeCqlValue:
    def test_escapes_backslashes_before_quotes(self):
        assert _escape_cql_value('TEST\\"') == 'TEST\\\\\\"'

    def test_no_escaping_needed(self):
        assert _escape_cql_value("Simple Title") == "Simple Title"


class TestPerformPageLookup:
    def test_returns_page_id_when_found(self):
        mock_client = MagicMock()
        mock_client.cql.return_value = {"results": [{"id": "123"}]}

        result = _perform_page_lookup(mock_client, "SPACE", "Title")
        assert result == "123"

    def test_raises_404_when_not_found(self):
        mock_client = MagicMock()
        mock_client.cql.return_value = {"results": []}

        with pytest.raises(HTTPException) as exc:
            _perform_page_lookup(mock_client, "SPACE", "Title")
        assert exc.value.status_code == 404

    def test_raises_500_on_unexpected_error(self):
        mock_client = MagicMock()
        mock_client.cql.side_effect = RuntimeError("connection failed")

        with pytest.raises(HTTPException) as exc:
            _perform_page_lookup(mock_client, "SPACE", "Title")
        assert exc.value.status_code == 500
