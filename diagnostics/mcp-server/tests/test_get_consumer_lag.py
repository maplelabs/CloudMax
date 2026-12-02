"""Unit tests for src/tools/get_consumer_lag.py.

confluent_kafka's AdminClient is mocked in every test: no live Kafka
broker is required or contacted.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from confluent_kafka import KafkaException, TopicPartition

from src.tools import get_consumer_lag as lag_module


def _future(result=None, exception=None):
    fut = MagicMock()
    if exception is not None:
        fut.result.side_effect = exception
    else:
        fut.result.return_value = result
    return fut


def _tp(topic, partition, offset):
    return SimpleNamespace(topic=topic, partition=partition, offset=offset)


@pytest.mark.asyncio
async def test_get_consumer_lag_success(monkeypatch):
    committed_tps = [_tp("orders", 0, 10), _tp("orders", 1, 5)]
    group_result = SimpleNamespace(topic_partitions=committed_tps)

    admin_client = MagicMock()
    admin_client.list_consumer_group_offsets.return_value = {
        "my-group": _future(result=group_result)
    }

    def fake_list_offsets(latest_req):
        # latest_req keys are TopicPartition-like objects built by the module
        out = {}
        for key in latest_req:
            offset = 20 if key.partition == 0 else 5
            out[key] = _future(result=SimpleNamespace(offset=offset))
        return out

    admin_client.list_offsets.side_effect = fake_list_offsets
    monkeypatch.setattr(lag_module, "AdminClient", MagicMock(return_value=admin_client))

    result = await lag_module.get_consumer_lag("my-group")

    assert result.error is None
    assert result.consumer_group == "my-group"
    assert result.total_lag == 10  # (20-10) + (5-5)
    assert result.partition_count == 2
    # Sorted by highest lag first.
    assert result.partitions[0].partition == 0
    assert result.partitions[0].lag == 10


@pytest.mark.asyncio
async def test_get_consumer_lag_group_not_found_key_error(monkeypatch):
    admin_client = MagicMock()
    admin_client.list_consumer_group_offsets.return_value = {}  # KeyError on lookup
    monkeypatch.setattr(lag_module, "AdminClient", MagicMock(return_value=admin_client))

    result = await lag_module.get_consumer_lag("missing-group")

    assert result.error is not None
    assert "not found" in result.error


@pytest.mark.asyncio
async def test_get_consumer_lag_kafka_exception_on_offsets(monkeypatch):
    admin_client = MagicMock()
    admin_client.list_consumer_group_offsets.return_value = {
        "my-group": _future(exception=KafkaException("broker down"))
    }
    monkeypatch.setattr(lag_module, "AdminClient", MagicMock(return_value=admin_client))

    result = await lag_module.get_consumer_lag("my-group")

    assert "Kafka error while fetching committed offsets" in result.error


@pytest.mark.asyncio
async def test_get_consumer_lag_no_committed_offsets(monkeypatch):
    group_result = SimpleNamespace(topic_partitions=[])
    admin_client = MagicMock()
    admin_client.list_consumer_group_offsets.return_value = {
        "my-group": _future(result=group_result)
    }
    monkeypatch.setattr(lag_module, "AdminClient", MagicMock(return_value=admin_client))

    result = await lag_module.get_consumer_lag("my-group", topic="orders")

    assert "No committed offsets found" in result.error


@pytest.mark.asyncio
async def test_get_consumer_lag_negative_offset_means_full_backlog(monkeypatch):
    committed_tps = [_tp("orders", 0, -1001)]  # no committed offset yet
    group_result = SimpleNamespace(topic_partitions=committed_tps)

    admin_client = MagicMock()
    admin_client.list_consumer_group_offsets.return_value = {
        "my-group": _future(result=group_result)
    }
    admin_client.list_offsets.return_value = {
        TopicPartition("orders", 0): _future(result=SimpleNamespace(offset=42))
    }
    monkeypatch.setattr(lag_module, "AdminClient", MagicMock(return_value=admin_client))

    result = await lag_module.get_consumer_lag("my-group")

    assert result.total_lag == 42
    assert result.partitions[0].current_offset == 0


@pytest.mark.asyncio
async def test_get_consumer_lag_unexpected_error(monkeypatch):
    monkeypatch.setattr(
        lag_module, "AdminClient", MagicMock(side_effect=ValueError("bad config"))
    )

    result = await lag_module.get_consumer_lag("my-group")

    assert "Unexpected error (ValueError)" in result.error
