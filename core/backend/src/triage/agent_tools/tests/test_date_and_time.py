"""
Unit tests for src/triage/agent_tools/date_and_time.py

These are pure-function tests: no DB, no LLM, no network calls.
The only non-determinism is "now", which we freeze via monkeypatching
the module's `datetime` where needed, or by computing expected deltas
relative to the actual call time with a tolerance window.
"""

from datetime import datetime, timezone, timedelta

import pytest

from src.triage.agent_tools.date_and_time import parse_relative_time


def _parse(expr: str) -> str:
    """Helper to invoke the underlying function of the @tool-wrapped callable."""
    return parse_relative_time.invoke({"time_expression": expr})


def _as_dt(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


class TestParseRelativeTimeNow:
    def test_now_returns_current_utc_time(self):
        before = datetime.now(timezone.utc)
        result = _parse("now")
        after = datetime.now(timezone.utc)

        result_dt = _as_dt(result)
        # Result should fall within the before/after window (allow 1s slack
        # for second-truncation in strftime).
        assert before - timedelta(seconds=1) <= result_dt <= after + timedelta(seconds=1)

    def test_now_is_case_insensitive_and_trims_whitespace(self):
        result_lower = _parse("  NOW  ")
        result_dt = _as_dt(result_lower)
        now = datetime.now(timezone.utc)
        assert abs((now - result_dt).total_seconds()) < 5

    def test_now_returns_iso8601_format_with_z_suffix(self):
        result = _parse("now")
        assert result.endswith("Z")
        # Should parse without raising
        _as_dt(result)


class TestParseRelativeTimeOffsets:
    @pytest.mark.parametrize(
        "expr,expected_delta",
        [
            ("now-5s", timedelta(seconds=5)),
            ("now-1m", timedelta(minutes=1)),
            ("now-2h", timedelta(hours=2)),
            ("now-3d", timedelta(days=3)),
            ("now-1w", timedelta(weeks=1)),
        ],
    )
    def test_valid_offsets_subtract_expected_delta(self, expr, expected_delta):
        before = datetime.now(timezone.utc)
        result_dt = _as_dt(_parse(expr))
        after = datetime.now(timezone.utc)

        assert before - expected_delta - timedelta(seconds=1) <= result_dt
        assert result_dt <= after - expected_delta + timedelta(seconds=1)

    def test_uppercase_unit_is_normalized(self):
        # Expression is lowercased internally before matching.
        result_dt = _as_dt(_parse("NOW-10M"))
        now = datetime.now(timezone.utc)
        expected = now - timedelta(minutes=10)
        assert abs((expected - result_dt).total_seconds()) < 5


class TestParseRelativeTimeInvalidInput:
    @pytest.mark.parametrize(
        "bad_expr",
        [
            "yesterday",
            "now-5.5m",   # fractional values not allowed
            "now -5m",    # space inside expression
            "now-5",      # missing unit
            "now-m",      # missing amount
            "5m",         # missing "now-" prefix
            "",
        ],
    )
    def test_invalid_expressions_raise_value_error(self, bad_expr):
        with pytest.raises(ValueError, match="Invalid time expression"):
            _parse(bad_expr)
