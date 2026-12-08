"""
Unit tests for Redis queue manager utilities (src.server.utilities.redis_queue_manager).

Redis/RQ/Scheduler are fully mocked - no live Redis server required.
"""
from unittest.mock import MagicMock, patch

import pytest
import redis

import src.server.utilities.redis_queue_manager as rqm


@pytest.fixture(autouse=True)
def reset_global_connection():
    """Ensure the module-level singleton connection is reset between tests."""
    rqm._redis_connection = None
    yield
    rqm._redis_connection = None


class TestGetRedisConnection:
    def test_creates_connection_with_env_config(self, monkeypatch):
        monkeypatch.setenv("REDIS_QUEUE_HOST", "myhost")
        monkeypatch.setenv("REDIS_QUEUE_PORT", "6380")
        monkeypatch.setenv("REDIS_QUEUE_AUTH", "secret")
        monkeypatch.setenv("REDIS_QUEUE_DB", "2")

        mock_instance = MagicMock()
        with patch("src.server.utilities.redis_queue_manager.redis.Redis", return_value=mock_instance) as mock_redis_cls:
            conn = rqm.get_redis_connection()

        mock_redis_cls.assert_called_once()
        _, kwargs = mock_redis_cls.call_args
        assert kwargs["host"] == "myhost"
        assert kwargs["port"] == 6380
        assert kwargs["password"] == "secret"
        assert kwargs["db"] == 2
        mock_instance.ping.assert_called_once()
        assert conn is mock_instance

    def test_reuses_existing_connection(self):
        rqm._redis_connection = MagicMock()
        existing = rqm._redis_connection

        with patch("src.server.utilities.redis_queue_manager.redis.Redis") as mock_redis_cls:
            conn = rqm.get_redis_connection()

        mock_redis_cls.assert_not_called()
        assert conn is existing

    def test_raises_and_resets_on_connection_error(self):
        mock_instance = MagicMock()
        mock_instance.ping.side_effect = redis.ConnectionError("unreachable")

        with patch("src.server.utilities.redis_queue_manager.redis.Redis", return_value=mock_instance):
            with pytest.raises(redis.ConnectionError):
                rqm.get_redis_connection()

        assert rqm._redis_connection is None


class TestGetQueue:
    def test_returns_queue_with_default_timeout(self):
        mock_conn = MagicMock()
        with patch(
            "src.server.utilities.redis_queue_manager.get_redis_connection",
            return_value=mock_conn,
        ), patch("src.server.utilities.redis_queue_manager.Queue") as mock_queue_cls:
            rqm.get_queue("myqueue")

        mock_queue_cls.assert_called_once_with("myqueue", connection=mock_conn, default_timeout=1800)

    def test_default_queue_name_is_default(self):
        with patch(
            "src.server.utilities.redis_queue_manager.get_redis_connection",
            return_value=MagicMock(),
        ), patch("src.server.utilities.redis_queue_manager.Queue") as mock_queue_cls:
            rqm.get_queue()

        args, _ = mock_queue_cls.call_args
        assert args[0] == "default"


class TestClearRedisQueues:
    def test_deletes_found_keys(self):
        mock_conn = MagicMock()
        mock_conn.scan_iter.return_value = iter([b"rq:queue:default", b"rq:job:1"])

        with patch(
            "src.server.utilities.redis_queue_manager.get_redis_connection",
            return_value=mock_conn,
        ):
            rqm.clear_redis_queues()

        mock_conn.delete.assert_called_once_with(b"rq:queue:default", b"rq:job:1")

    def test_noop_when_no_keys_found(self):
        mock_conn = MagicMock()
        mock_conn.scan_iter.return_value = iter([])

        with patch(
            "src.server.utilities.redis_queue_manager.get_redis_connection",
            return_value=mock_conn,
        ):
            rqm.clear_redis_queues()

        mock_conn.delete.assert_not_called()

    def test_reraises_on_error(self):
        mock_conn = MagicMock()
        mock_conn.scan_iter.side_effect = RuntimeError("boom")

        with patch(
            "src.server.utilities.redis_queue_manager.get_redis_connection",
            return_value=mock_conn,
        ):
            with pytest.raises(RuntimeError):
                rqm.clear_redis_queues()


class TestCloseRedisConnection:
    def test_closes_and_clears_global(self):
        mock_conn = MagicMock()
        rqm._redis_connection = mock_conn

        rqm.close_redis_connection()

        mock_conn.close.assert_called_once()
        assert rqm._redis_connection is None

    def test_noop_when_no_connection(self):
        rqm._redis_connection = None
        rqm.close_redis_connection()  # should not raise
        assert rqm._redis_connection is None


class TestGetScheduler:
    def test_builds_scheduler_from_queue(self):
        mock_queue = MagicMock()
        mock_queue.connection = MagicMock()

        with patch(
            "src.server.utilities.redis_queue_manager.get_queue",
            return_value=mock_queue,
        ), patch("src.server.utilities.redis_queue_manager.Scheduler") as mock_scheduler_cls:
            rqm.get_scheduler("myqueue")

        mock_scheduler_cls.assert_called_once_with(connection=mock_queue.connection, queue=mock_queue)
