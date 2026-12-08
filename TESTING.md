# Testing

This document defines unit-test scope and the exact local commands for each
application area: backend, frontend, code-triage agent, and diagnostics.
It distinguishes unit tests from integration or manual tests so the unit
suites stay fast, deterministic, and self-contained.

## Backend

- **Location:** `core/backend/src/` (`alert_grouping/tests/`,
  `server/apis_v1_tests/`, `server/async_workers/tests/`,
  `server/services/tests/`, `server/utilities/tests/`,
  `server/utilities_tests/`, `triage/agent_tools/tests/`,
  `triage/agents/tests/`, `triage/utilities/tests/`,
  `triage/workflows/tests/`, `triage_evaluation/tests/`,
  `triage_evaluation/utilities_tests/`)
- **Command:**

  ```bash
  cd core/backend
  pytest
  ```

- **Classification:** Unit tests. `pytest` discovers and runs 694 tests with
  zero collection errors: 303 new tests added by this PR (303 passed), plus
  391 pre-existing tests (364 passed, 26 failed, 1 pre-existing skip for an
  unavailable Confluence mock server).
- **Known pre-existing failures (not introduced by this PR):** 26 tests across
  5 files that existed before this PR fail on `main` today — tracked in
  issues #94 (`test_webhooks.py`, 18 tests), #95 (`test_config.py`, 3 tests),
  #96 (`test_runbooks.py`, 3 tests), #97 (`test_stats_duplicate_fix.py`,
  1 test), #98 (`test_alert_grouping_service.py`, 1 test). These are
  unrelated to the UT-01 scope and should be fixed separately before the
  backend suite is wired into CI.
- **Dependency note:** `conftest.py` starts a PostgreSQL container via
  `testcontainers` for each test session, so Docker must be running locally.
  No other live service is required.

## Frontend

- **Location:** `core/frontend/src/` (`utils/tests/helper.test.ts`,
  `utils/tests/jwt.test.ts`, `components/pages/__tests__/login.test.tsx`)
- **Command:**

  ```bash
  cd core/frontend
  npm test
  ```

- **Classification:** Unit tests. `vitest run` (non-watch) discovers and runs
  17 tests, all passing, with zero collection errors. Covers pure utilities
  (`toTitleCase`, JWT decode/expiry helpers) and the `Login` page's submit
  success, failure, and pending-state behavior.
- **Dependency note:** `authService.login`, `useNavigate`, and `sonner`
  are mocked, so no backend, network, or credentials are required.

## Code-triage Agent

- **Location:** `agents/code-triage/tests/` (`test_config.py`,
  `test_a2a_executor.py`, `test_mcp_tools.py`, `test_agent_helpers.py`)
- **Command:**

  ```bash
  cd agents/code-triage
  pytest
  ```

- **Classification:** Unit tests. `pytest` discovers and runs 58 tests, all
  passing, with zero collection errors. Covers request validation and
  size/format limits (`_validate_triage_inputs`, repository format), A2A executor
  success/failure handling (`execute()` wrapping of `ValueError`/
  `RuntimeError`/unexpected exceptions into the documented error contract),
  config validation (`validate_config()` for AWS Bedrock and Azure Anthropic
  modes), GitHub MCP error classification (auth, timeout, rate limiting,
  HTTP errors, not-found) in `mcp_tools.py`, and LLM
  infrastructure-error classification helpers in `agent.py`.
- **Dependency note:** The LLM client (`CodeTriagingAgent`), AWS Bedrock
  boto3 client, GitHub REST API (via `respx`), and the MCP `get_file_contents`
  tool are all mocked/stubbed, so tests run without `BEDROCK_API_KEY`,
  `GITHUB_TOKEN`, or any live network/cloud access. `tests/conftest.py` sets
  placeholder environment values before `src.config` is imported.

## Diagnostics

- **Location:** `diagnostics/mcp-server/tests/` (`test_settings.py`,
  `test_db_check_access.py`, `test_db_check_connections.py`,
  `test_db_check_locks.py`, `test_get_consumer_lag.py`,
  `test_opa_middleware.py`)
- **Command:**

  ```bash
  cd diagnostics/mcp-server
  pytest
  ```

- **Classification:** Unit tests. `pytest` discovers and runs 36 tests, all
  passing, with zero collection errors. Covers config parsing and env-var
  overrides (`Settings`), PostgreSQL tool error handling (`db_check_access`,
  `db_check_connections`, `db_check_locks`), Kafka consumer-lag computation
  (`get_consumer_lag`), and OPA authorization middleware (`OPAClient`,
  `OPAAuthorizationMiddleware`). `tests/test_with_bedrock_https.py` is a
  separate **integration/manual test**: it requires a live Kubernetes
  deployment and real AWS Bedrock credentials, has no `test_*` functions, and
  is excluded from the unit suite via `pytest.ini`
  (`addopts = --ignore=tests/test_with_bedrock_https.py`). The remaining
  `tests/*.py` scripts (`kafka_producer.py`, `create_consumer_lag.py`,
  `multi_server_client.py`, `postgres_diagnostic_client.py`,
  `run_mcp_server.py`, `run_complete_workflow.py`) are manual utility/client
  scripts, not pytest unit tests.
- **Dependency note:** `psycopg2.connect`, `confluent_kafka.AdminClient`,
  and `httpx.AsyncClient` are mocked, so no live Kafka broker, PostgreSQL
  server, OPA server, or AWS Bedrock credentials are required.

## External Services and Credentials Not Required

Unit test commands listed above must not require the following:

| Area | Must not require |
|---|---|
| Backend | Production database, live AWS/OpenAI/Anthropic credentials, live observability systems (Grafana, Kafka, APM) |
| Frontend | A running backend API, live network calls, a real browser (uses simulated `jsdom` environment) |
| Code-triage agent | Real AWS/Bedrock/Anthropic credentials, live MCP or GitHub access |
| Diagnostics | A live Kafka broker, a live PostgreSQL server, a live OPA server, real AWS Bedrock credentials |

## Command Verification Notes

| Area | Discovers tests | Exits nonzero on failure | Empty suite is not reported as success |
|---|---|---|---|
| Backend | Yes (694 collected) | Yes (pytest default) | N/A (tests exist) |
| Frontend | Yes (17 collected) | Yes (`vitest run` exits nonzero on failure) | N/A (tests exist) |
| Code-triage agent | Yes (58 collected) | Yes (pytest default) | N/A (tests exist) |
| Diagnostics | Yes (36 collected, integration script excluded via `pytest.ini`) | Yes (pytest default) | N/A (tests exist) |
