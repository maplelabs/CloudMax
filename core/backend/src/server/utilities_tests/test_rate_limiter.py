"""
Unit tests for src.server.utilities.rate_limiter.TokenRateLimiter.

All external dependencies are isolated:
- `tiktoken.get_encoding` is mocked so no network call / encoding download
  ever happens during tests.
- `time.sleep` is patched so rate-limit-wait behavior is tested without any
  real delay.
"""

from unittest.mock import MagicMock, patch

import pytest

from src.server.utilities.rate_limiter import TokenRateLimiter


@pytest.fixture
def mock_encoder():
    """A fake tiktoken encoder: 1 token per whitespace-split word."""
    encoder = MagicMock()
    encoder.encode.side_effect = lambda text: text.split()
    return encoder


@pytest.fixture
def limiter(mock_encoder):
    with patch("src.server.utilities.rate_limiter.tiktoken.get_encoding", return_value=mock_encoder):
        yield TokenRateLimiter(tokens_per_minute=100)


class TestInitialization:
    def test_initial_stats_are_zeroed(self, limiter):
        stats = limiter.get_stats()
        assert stats["total_tokens_consumed"] == 0
        assert stats["requests_made"] == 0
        assert stats["rate_limit_hits"] == 0
        assert stats["tokens_per_minute"] == 100

    def test_falls_back_gracefully_when_tiktoken_unavailable(self):
        with patch(
            "src.server.utilities.rate_limiter.tiktoken.get_encoding",
            side_effect=Exception("no encoding available"),
        ):
            limiter = TokenRateLimiter(tokens_per_minute=100)
        assert limiter.encoder is None
        # Falls back to whitespace word-count when no encoder is present.
        assert limiter.count_tokens_with_tiktoken("one two three") == 3


class TestCountTokens:
    def test_counts_tokens_using_encoder(self, limiter):
        assert limiter.count_tokens_with_tiktoken("one two three") == 3

    def test_falls_back_to_word_count_when_encoder_raises(self, limiter):
        limiter.encoder.encode.side_effect = Exception("boom")
        assert limiter.count_tokens_with_tiktoken("four more words here") == 4


class TestAcquire:
    def test_acquire_succeeds_within_budget(self, limiter):
        assert limiter._acquire(50, blocking=True) is True
        stats = limiter.get_stats()
        assert stats["total_tokens_consumed"] == 50
        assert stats["requests_made"] == 1
        assert stats["current_minute_usage"] == 50

    def test_acquire_non_blocking_fails_when_over_budget(self, limiter):
        limiter._acquire(90, blocking=True)
        assert limiter._acquire(50, blocking=False) is False
        # Failed non-blocking acquire must not count as a request or hit.
        assert limiter.get_stats()["requests_made"] == 1

    def test_acquire_blocking_waits_then_resets_window(self, limiter):
        with patch("src.server.utilities.rate_limiter.time.sleep") as mock_sleep:
            limiter._acquire(90, blocking=True)
            assert limiter._acquire(50, blocking=True) is True
            mock_sleep.assert_called_once()
        stats = limiter.get_stats()
        assert stats["rate_limit_hits"] == 1
        assert stats["total_tokens_consumed"] == 140

    def test_window_resets_after_sixty_seconds(self, limiter):
        limiter._acquire(90, blocking=True)
        limiter.minute_window_start -= 61  # simulate a minute elapsing
        assert limiter._acquire(50, blocking=True) is True
        assert limiter.tokens_used_this_minute == 50


class TestOnChatModelStart:
    def test_ignores_empty_message_batches(self, limiter):
        limiter.on_chat_model_start({}, [[]], run_id="run-1")
        assert limiter.get_stats()["requests_made"] == 0

    def test_estimates_tokens_and_acquires(self, limiter):
        msg = MagicMock()
        msg.content = "hello world"
        limiter.on_chat_model_start({}, [[msg]], run_id="run-1")

        stats = limiter.get_stats()
        assert stats["requests_made"] == 1
        # 2 tokens * 1.15 overhead, truncated to int = 2
        assert stats["total_tokens_consumed"] == 2
        assert "run-1" in limiter._pending_estimates


class TestOnLlmEnd:
    def test_does_nothing_without_usage_callback(self, limiter):
        limiter.on_llm_end(response=MagicMock(), run_id="run-1")
        assert limiter.get_stats()["total_tokens_consumed"] == 0

    def test_refunds_overestimated_tokens_on_cache_read(self, limiter):
        limiter._pending_estimates["run-1"] = 100
        limiter.tokens_used_this_minute = 100
        limiter.total_tokens_consumed = 100

        limiter.usage_callback = MagicMock()
        limiter.usage_callback.usage_metadata = {
            "claude": {
                "input_tokens": 40,
                "input_token_details": {"cache_read": 50, "cache_creation": 0},
            }
        }

        limiter.on_llm_end(response=MagicMock(), run_id="run-1")

        stats = limiter.get_stats()
        # actual_against_limit = 40 + 0 = 40, refund = 100 - 40 = 60
        assert stats["current_minute_usage"] == 40
        assert stats["total_tokens_consumed"] == 40
        assert stats["total_cache_read_tokens"] == 50

    def test_no_refund_when_no_cache_read(self, limiter):
        limiter._pending_estimates["run-1"] = 100
        limiter.tokens_used_this_minute = 100
        limiter.total_tokens_consumed = 100

        limiter.usage_callback = MagicMock()
        limiter.usage_callback.usage_metadata = {
            "claude": {
                "input_tokens": 100,
                "input_token_details": {"cache_read": 0, "cache_creation": 0},
            }
        }

        limiter.on_llm_end(response=MagicMock(), run_id="run-1")

        stats = limiter.get_stats()
        assert stats["current_minute_usage"] == 100
        assert stats["total_tokens_consumed"] == 100
