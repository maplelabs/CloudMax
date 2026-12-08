"""Shared pytest fixtures/setup for diagnostics/mcp-server unit tests.

These tests are local, deterministic unit tests: no live Kafka broker, no
live PostgreSQL server, and no real AWS Bedrock credentials are required.
All external I/O (psycopg2 connections, confluent_kafka AdminClient, OPA
HTTP calls) is mocked at the call site in each test module.
"""
import os
import sys
from pathlib import Path

# Make `src` importable regardless of the current working directory the
# tests are invoked from (mirrors agents/code-triage/tests/conftest.py).
ROOT_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT_DIR))

# Ensure Settings() picks up safe, local-only defaults even if a developer
# has a .env file lying around with real credentials.
os.environ.setdefault("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
os.environ.setdefault("POSTGRES_HOST", "localhost")
os.environ.setdefault("POSTGRES_PASSWORD", "test-password")
os.environ.setdefault("USE_SSL", "false")
