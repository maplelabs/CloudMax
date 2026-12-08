"""Unit tests for src/tools/db_check_access.py.

psycopg2.connect is mocked in every test: no live PostgreSQL server is
required or contacted.
"""
import asyncio
from unittest.mock import MagicMock

import pytest
from psycopg2 import OperationalError

from src.tools import db_check_access


def _make_fake_connection():
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    return conn, cursor


@pytest.mark.asyncio
async def test_check_access_success(monkeypatch):
    conn, cursor = _make_fake_connection()
    monkeypatch.setattr(db_check_access.psycopg2, "connect", MagicMock(return_value=conn))

    result = await db_check_access.check_access()

    assert result.db_accessible is True
    assert result.error is None
    cursor.execute.assert_called_once_with("SELECT 1")
    conn.close.assert_called_once()


@pytest.mark.asyncio
async def test_check_access_operational_error(monkeypatch):
    monkeypatch.setattr(
        db_check_access.psycopg2,
        "connect",
        MagicMock(side_effect=OperationalError("could not connect to server")),
    )

    result = await db_check_access.check_access()

    assert result.db_accessible is False
    assert "Database connection failed" in result.error


@pytest.mark.asyncio
async def test_check_access_unexpected_error(monkeypatch):
    monkeypatch.setattr(
        db_check_access.psycopg2,
        "connect",
        MagicMock(side_effect=ValueError("boom")),
    )

    result = await db_check_access.check_access()

    assert result.db_accessible is False
    assert "Unexpected error (ValueError)" in result.error


@pytest.mark.asyncio
async def test_check_access_uses_provided_database_url(monkeypatch):
    conn, _cursor = _make_fake_connection()
    connect_mock = MagicMock(return_value=conn)
    monkeypatch.setattr(db_check_access.psycopg2, "connect", connect_mock)

    await db_check_access.check_access(database_url="postgresql://u:p@host/db")

    args, kwargs = connect_mock.call_args
    assert args[0] == "postgresql://u:p@host/db"


@pytest.mark.asyncio
async def test_check_access_times_out(monkeypatch):
    # Simulate the operation exceeding TOOL_TIMEOUT_SECONDS by forcing
    # asyncio.wait_for to raise TimeoutError directly, so the test stays fast.
    # The coroutine passed in is awaited (not discarded) to avoid an
    # "never awaited" RuntimeWarning, then we raise the timeout ourselves.
    async def fake_wait_for(coro, timeout):
        coro.close()
        raise asyncio.TimeoutError()

    monkeypatch.setattr(db_check_access.asyncio, "wait_for", fake_wait_for)

    result = await db_check_access.check_access()

    assert result.db_accessible is False
    assert "timed out" in result.error
