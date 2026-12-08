"""
Unit tests for src/triage/utilities/cache_metrics.py

Pure-function tests: extract_and_log_cache_metrics only does arithmetic and
logging, no I/O. We verify its return contract for each branch.
"""

from src.triage.utilities.cache_metrics import extract_and_log_cache_metrics


def _usage(cache_read=0, cache_creation=0, model="model_1"):
    return {
        model: {
            "input_token_details": {
                "cache_read": cache_read,
                "cache_creation": cache_creation,
            }
        }
    }


class TestCacheCreated:
    def test_cache_write_only_marks_created(self):
        result = extract_and_log_cache_metrics(
            usage_metadata=_usage(cache_read=0, cache_creation=500),
            input_tokens=1000,
            context_id="triage_id=1",
        )
        assert result["cache_status"] == "created"
        assert result["total_cache_write"] == 500
        assert result["total_cache_read"] == 0
        assert result["cache_hit_rate"] == 0.0


class TestCacheHit:
    def test_pure_cache_hit(self):
        result = extract_and_log_cache_metrics(
            usage_metadata=_usage(cache_read=1000, cache_creation=0),
            input_tokens=1500,
            context_id="group_id=6",
        )
        assert result["cache_status"] == "hit"
        assert result["total_cache_read"] == 1000
        assert result["total_cache_write"] == 0
        assert round(result["cache_hit_rate"], 1) == 66.7


class TestPartialCache:
    def test_mixed_read_and_write_is_partial(self):
        result = extract_and_log_cache_metrics(
            usage_metadata=_usage(cache_read=300, cache_creation=200),
            input_tokens=1000,
            context_id="triage_id=2",
        )
        assert result["cache_status"] == "partial"
        assert result["total_cache_read"] == 300
        assert result["total_cache_write"] == 200


class TestNoCache:
    def test_no_cache_activity_with_input_tokens(self):
        result = extract_and_log_cache_metrics(
            usage_metadata=_usage(cache_read=0, cache_creation=0),
            input_tokens=1000,
            context_id="triage_id=3",
        )
        assert result["cache_status"] == "none"
        assert result["cache_hit_rate"] == 0.0


class TestEdgeCase:
    def test_cache_activity_without_input_tokens_is_edge_case(self):
        result = extract_and_log_cache_metrics(
            usage_metadata=_usage(cache_read=10, cache_creation=5),
            input_tokens=0,
            context_id="triage_id=4",
        )
        assert result["cache_status"] == "edge_case"
        assert result["total_cache_read"] == 10
        assert result["total_cache_write"] == 5

    def test_zero_tokens_and_zero_cache_is_none(self):
        result = extract_and_log_cache_metrics(
            usage_metadata=_usage(cache_read=0, cache_creation=0),
            input_tokens=0,
            context_id="triage_id=5",
        )
        assert result["cache_status"] == "none"
        assert result["total_cache_read"] == 0
        assert result["total_cache_write"] == 0


class TestMultipleModels:
    def test_aggregates_across_multiple_models(self):
        usage_metadata = {
            "model_1": {"input_token_details": {"cache_read": 100, "cache_creation": 0}},
            "model_2": {"input_token_details": {"cache_read": 50, "cache_creation": 20}},
        }
        result = extract_and_log_cache_metrics(
            usage_metadata=usage_metadata,
            input_tokens=1000,
            context_id="triage_id=6",
        )
        assert result["total_cache_read"] == 150
        assert result["total_cache_write"] == 20
        assert result["cache_status"] == "partial"

    def test_missing_input_token_details_defaults_to_zero(self):
        usage_metadata = {"model_1": {}}
        result = extract_and_log_cache_metrics(
            usage_metadata=usage_metadata,
            input_tokens=1000,
            context_id="triage_id=7",
        )
        assert result["total_cache_read"] == 0
        assert result["total_cache_write"] == 0
        assert result["cache_status"] == "none"

    def test_empty_usage_metadata(self):
        result = extract_and_log_cache_metrics(
            usage_metadata={},
            input_tokens=1000,
            context_id="triage_id=8",
        )
        assert result["total_cache_read"] == 0
        assert result["total_cache_write"] == 0
        assert result["cache_status"] == "none"
