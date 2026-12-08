"""Unit tests for src/tools/db_check_connections.py.

psycopg2.connect is mocked in every test: no live PostgreSQL server is
required or contacted.
"""
from unittest.mock import MagicMock

import pytest
from psycopg2 import OperationalError

from src.tools import db_check_connections


def _make_fake_connection(row):
    conn = MagicMock()
    cursor = MagicMock()
    cursor.fetchone.return_value = row
    conn.cursor.return_value = cursor
    return conn


@pytest.mark.asyncio
async def test_check_max_connections_normal_usage(monkeypatch):
    conn = _make_fake_connection(row=(100, 10))
    monkeypatch.setattr(db_check_connections.psycopg2, "connect", MagicMock(return_value=conn))

    result = await db_check_connections.check_max_connections()

    assert result.connection_count == 10
    assert result.max_connection_limit == 100
    assert result.usage_percentage == 10.0
    assert result.max_connections_reached is False
    assert result.error is None


@pytest.mark.asyncio
async def test_check_max_connections_at_saturation_threshold(monkeypatch):
    conn = _make_fake_connection(row=(100, 95))
    monkeypatch.setattr(db_check_connections.psycopg2, "connect", MagicMock(return_value=conn))

    result = await db_check_connections.check_max_connections()

    assert result.usage_percentage == 95.0
    assert result.max_connections_reached is True


@pytest.mark.asyncio
async def test_check_max_connections_no_row_returned(monkeypatch):
    conn = _make_fake_connection(row=None)
    monkeypatch.setattr(db_check_connections.psycopg2, "connect", MagicMock(return_value=conn))

    result = await db_check_connections.check_max_connections()

    assert result.error == "Failed to retrieve connection statistics"
    assert result.connection_count == 0


@pytest.mark.asyncio
async def test_check_max_connections_operational_error(monkeypatch):
    monkeypatch.setattr(
        db_check_connections.psycopg2,
        "connect",
        MagicMock(side_effect=OperationalError("no route to host")),
    )

    result = await db_check_connections.check_max_connections()

    assert result.max_connections_reached is False
    assert "Database connection failed" in result.error


@pytest.mark.asyncio
async def test_check_max_connections_query_error(monkeypatch):
    conn = MagicMock()
    cursor = MagicMock()
    cursor.execute.side_effect = RuntimeError("syntax error")
    conn.cursor.return_value = cursor
    monkeypatch.setattr(db_check_connections.psycopg2, "connect", MagicMock(return_value=conn))

    result = await db_check_connections.check_max_connections()

    assert "Query failed (RuntimeError)" in result.error
