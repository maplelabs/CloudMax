# High API Failure Rate - Booking Details / Search Diagnostic Runbook

## Alert Overview

**Alert Condition:** `sum by (instance, job, path) (increase(nginx_http_response_count_total{status=~"5.."}[5m])) > 0`
**Threshold:** Any 5xx occurrence in the 5m window for a given endpoint path
**Severity:** Critical
**Impact:** API callers (hotel reservation app) receiving 5xx errors on one or more endpoints.

---

## Diagnostic Workflow

This procedure only uses data sources actually reachable in this
environment: Prometheus metrics and Loki logs via the Grafana MCP server,
plus Code Triage Agent when a genuine application exception is found.

### Step 1: Identify Which Endpoint/Service Is Failing

**Query (Prometheus, via Grafana):**
```
sum by (instance, job, path) (increase(nginx_http_response_count_total{status=~"5.."}[5m]))
```
Note: this metric does NOT carry `namespace`/`pod` labels in this Docker
Compose environment (no Kubernetes) -- group by `path` instead, e.g.
`/api/bookings/<id>/details` or `/api/search`. Infer the failing backend
service from the path itself (e.g. a `/api/bookings/...` path points to
`booking-service`, `/api/search` points to `search-service`). Check the
`nginx Performance Dashboard` in the `Hotel Monitoring` folder for the same
breakdown visually.

### Step 2: Pull Application Logs for the Failing Service

**Query (Loki, via Grafana):** `{service="<failing-service-name>"}`
e.g. `{service="booking-service"}` or `{service="search-service"}`,
time range: the alert's firing time, ±10 minutes.

**Look specifically for:**
- A Postgres **statement timeout** error (`canceling statement due to
  statement timeout`, `QueryCanceled`, `OperationalError`) raised from
  within `GetBookingDetails` — this is a genuine driver-level exception
  with a Python/Node stack trace and file:line references into the
  `booking-service` or `booking-post-processing-service` source.
- An Elasticsearch timeout/connection error from `search-service`
  (`RequestTimeout`, `ConnectionTimeout`, index-not-found errors).
- Any other uncaught exception with a file:line reference.

### Step 3: Hand Off to Code Triage Agent (only if Step 2 found a real exception)

If Step 2 surfaced an actual exception with a stack trace / file:line
reference (not just "500 Internal Server Error" with no trace), use
`transfer_to_code_triage_agent` with:
- The exact exception text and file:line reference found in the logs
- The repository below

The error and stack trace will show container paths such as `/app/services/booking_service.py`. Before calling the Code Triage Agent, rewrite every such path by replacing `/app/` with `target-applications/hotel-reservation-application/src/backend/services/booking_service/`, so the agent fetches the correct file from the repository below.

**repository:** maplelabs/fault-injector

If Step 2 found no stack trace (e.g. the 500 is a generic handled error
response with no underlying exception logged), do NOT invoke Code Triage
Agent — state this explicitly as a fact instead of guessing a root cause.

---

## Root Cause Output

State the root cause using only evidence actually collected above.

**Example — statement timeout:**
> Root Cause: PostgreSQL statement timeout on the `GetBookingDetails` query.
> booking-service logs show a `QueryCanceled: canceling statement due to
> statement timeout` exception during the alert window, handed off to Code
> Triage Agent for code-level analysis of the query path.

**Example — insufficient evidence (acceptable outcome):**
> Investigation Status: Unable to determine root cause.
> Reason: 5xx rate confirmed via metrics, but no error-level logs or
> exception traces were found for the affected service in the alert's
> ±10 minute window.
