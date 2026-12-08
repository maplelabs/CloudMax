"""
Unit tests for LLMMetricsTracker (src.server.utilities.llm_metrics_tracker).
"""
import time
from uuid import uuid4

from src.server.utilities.llm_metrics_tracker import LLMMetricsTracker


class TestLLMMetricsTracker:
    def test_initial_stats_are_zero(self):
        tracker = LLMMetricsTracker()
        stats = tracker.get_stats()
        assert stats["total_llm_calls"] == 0
        assert stats["p95_latency_sec"] == 0.0

    def test_records_latency_and_call_count_for_single_call(self):
        tracker = LLMMetricsTracker()
        run_id = uuid4()

        tracker.on_chat_model_start({}, [[]], run_id=run_id)
        time.sleep(0.01)
        tracker.on_llm_end(response=None, run_id=run_id)

        stats = tracker.get_stats()
        assert stats["total_llm_calls"] == 1
        assert stats["p95_latency_sec"] > 0
        assert run_id not in tracker.run_start_times

    def test_tracks_multiple_concurrent_runs_independently(self):
        tracker = LLMMetricsTracker()
        run_id_1 = uuid4()
        run_id_2 = uuid4()

        tracker.on_chat_model_start({}, [[]], run_id=run_id_1)
        tracker.on_chat_model_start({}, [[]], run_id=run_id_2)

        tracker.on_llm_end(response=None, run_id=run_id_1)
        tracker.on_llm_end(response=None, run_id=run_id_2)

        stats = tracker.get_stats()
        assert stats["total_llm_calls"] == 2
        assert len(tracker.api_latencies_sec) == 2

    def test_on_llm_end_without_start_is_noop(self):
        tracker = LLMMetricsTracker()
        unknown_run_id = uuid4()

        # Should not raise, and should not record a call
        tracker.on_llm_end(response=None, run_id=unknown_run_id)

        stats = tracker.get_stats()
        assert stats["total_llm_calls"] == 0

    def test_p95_latency_computed_across_multiple_calls(self):
        tracker = LLMMetricsTracker()
        tracker.api_latencies_sec = [0.1, 0.2, 0.3, 0.4, 0.5]
        tracker.total_llm_calls = 5

        stats = tracker.get_stats()
        assert stats["total_llm_calls"] == 5
        assert stats["p95_latency_sec"] > 0.4
