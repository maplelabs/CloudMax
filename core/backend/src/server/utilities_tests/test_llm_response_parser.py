"""
Unit tests for src.server.utilities.llm_response_parser.

Pure parsing/validation logic with no database, network, or LLM calls.
"""

from src.server.utilities.llm_response_parser import (
    extract_json_from_markdown,
    parse_llm_json_response,
    extract_content_from_response,
    parse_llm_response_with_fallback,
)


class TestExtractJsonFromMarkdown:
    def test_extracts_from_json_fenced_block(self):
        content = '```json\n{"key": "value"}\n```'
        assert extract_json_from_markdown(content) == '{"key": "value"}'

    def test_extracts_from_generic_fenced_block(self):
        content = '```\n{"key": "value"}\n```'
        assert extract_json_from_markdown(content) == '{"key": "value"}'

    def test_returns_as_is_when_no_code_block(self):
        content = '{"key": "value"}'
        assert extract_json_from_markdown(content) == '{"key": "value"}'

    def test_strips_surrounding_whitespace(self):
        content = '   \n```json\n{"a": 1}\n```\n  '
        assert extract_json_from_markdown(content) == '{"a": 1}'


class TestParseLlmJsonResponse:
    def test_parses_valid_json_in_markdown(self):
        result = parse_llm_json_response('```json\n{"decisions": []}\n```')
        assert result == {"decisions": []}

    def test_parses_valid_json_without_markdown(self):
        result = parse_llm_json_response('{"a": 1, "b": [1, 2, 3]}')
        assert result == {"a": 1, "b": [1, 2, 3]}

    def test_returns_default_on_malformed_json(self):
        result = parse_llm_json_response("this is not json", default={"fallback": True})
        assert result == {"fallback": True}

    def test_returns_none_default_when_no_default_given(self):
        assert parse_llm_json_response("not json at all") is None

    def test_returns_default_on_non_string_input(self):
        # AttributeError path: non-string content without .strip()
        assert parse_llm_json_response(None, default="fallback") == "fallback"


class TestExtractContentFromResponse:
    def test_extracts_from_object_with_content_attribute(self):
        class MockResponse:
            content = "Hello"

        assert extract_content_from_response(MockResponse()) == "Hello"

    def test_returns_direct_string_unchanged(self):
        assert extract_content_from_response("Direct string") == "Direct string"

    def test_extracts_from_list_of_text_dict_blocks(self):
        class MockResponse:
            content = [{"text": "part one"}, {"text": "part two"}]

        assert extract_content_from_response(MockResponse()) == "part one part two"

    def test_extracts_from_list_of_plain_string_blocks(self):
        class MockResponse:
            content = ["part one", "part two"]

        assert extract_content_from_response(MockResponse()) == "part one part two"

    def test_ignores_blocks_without_text_key_or_wrong_type(self):
        class MockResponse:
            content = [{"not_text": "x"}, 123, {"text": "kept"}]

        assert extract_content_from_response(MockResponse()) == "kept"

    def test_strips_whitespace_from_string_content(self):
        class MockResponse:
            content = "  padded content  "

        assert extract_content_from_response(MockResponse()) == "padded content"


class TestParseLlmResponseWithFallback:
    def test_returns_parsed_dict_when_expected_keys_present(self):
        class MockResponse:
            content = '```json\n{"decisions": []}\n```'

        result = parse_llm_response_with_fallback(MockResponse(), expected_keys=["decisions"])
        assert result == {"decisions": []}

    def test_returns_default_when_expected_key_missing(self):
        class MockResponse:
            content = '{"other_key": 1}'

        result = parse_llm_response_with_fallback(
            MockResponse(), expected_keys=["decisions"], default={"decisions": []}
        )
        assert result == {"decisions": []}

    def test_returns_empty_dict_default_when_none_given_and_parse_fails(self):
        class MockResponse:
            content = "not valid json"

        result = parse_llm_response_with_fallback(MockResponse())
        assert result == {}

    def test_returns_default_on_unexpected_exception(self):
        class ExplodingResponse:
            @property
            def content(self):
                raise RuntimeError("boom")

        result = parse_llm_response_with_fallback(ExplodingResponse(), default={"safe": True})
        assert result == {"safe": True}

    def test_no_expected_keys_returns_parsed_result_directly(self):
        class MockResponse:
            content = '{"anything": "goes"}'

        result = parse_llm_response_with_fallback(MockResponse())
        assert result == {"anything": "goes"}
