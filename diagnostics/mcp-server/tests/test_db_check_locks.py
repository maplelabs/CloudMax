"""Unit tests for src/tools/db_check_locks.py.

psycopg2.connect is mocked in every test: no live PostgreSQL server is
required or contacted.
"""
from unittest.mock import MagicMock

import pytest
from psycopg2 import OperationalError

from src.tools import db_check_locks


def _make_fake_connection(rows):
    conn = MagicMock()
    cursor = MagicMock()
    cursor.fetchall.return_value = rows
    conn.cursor.return_value = cursor
    return conn


@pytest.mark.asyncio
async def test_check_write_locks_none_pending(monkeypatch):
    conn = _make_fake_connection(rows=[])
    monkeypatch.setattr(db_check_locks.psycopg2, "connect", MagicMock(return_value=conn))

    result = await db_check_locks.check_write_locks()

    assert result.has_pending_locks is False
    assert result.pending_lock_count == 0
    assert result.locks is None
    assert result.error is None


@pytest.mark.asyncio
async def test_check_write_locks_with_pending_locks_and_query_truncation(monkeypatch):
    long_query = "SELECT " + "x" * 300
    rows = [
        (123, "bookings", "ExclusiveLock", False, long_query, "active"),
        (456, None, "RowExclusiveLock", False, None, "idle"),
    ]
    conn = _make_fake_connection(rows=rows)
    monkeypatch.setattr(db_check_locks.psycopg2, "connect", MagicMock(return_value=conn))

    result = await db_check_locks.check_write_locks()

    assert result.has_pending_locks is True
    assert result.pending_lock_count == 2
    assert len(result.locks) == 2
    first = result.locks[0]
    assert first.pid == 123
    assert first.table_name == "bookings"
    assert len(first.query) == 200
    second = result.locks[1]
    assert second.table_name is None
    assert second.query is None


@pytest.mark.asyncio
async def test_check_write_locks_operational_error(monkeypatch):
    monkeypatch.setattr(
        db_check_locks.psycopg2,
        "connect",
        MagicMock(side_effect=OperationalError("timeout expired")),
    )

    result = await db_check_locks.check_write_locks()

    assert result.has_pending_locks is False
    assert "Database connection failed" in result.error


@pytest.mark.asyncio
async def test_check_write_locks_unexpected_error(monkeypatch):
    conn = MagicMock()
    cursor = MagicMock()
    cursor.execute.side_effect = KeyError("oops")
    conn.cursor.return_value = cursor
    monkeypatch.setattr(db_check_locks.psycopg2, "connect", MagicMock(return_value=conn))

    result = await db_check_locks.check_write_locks()

    assert "Query failed (KeyError)" in result.error
