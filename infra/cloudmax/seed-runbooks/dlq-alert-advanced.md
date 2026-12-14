# Dead Letter Queue Alert - Diagnostic Runbook

## Alert Overview

**Alert Condition:** `increase(kafka_topic_partition_current_offset{topic="booking-events-dlq"}[5m]) > 0`
**Threshold:** Greater than 0 (any growth in the DLQ topic in the last 5 minutes)
**Severity:** Critical
**Impact:** Messages failing to process, leading to incomplete business transactions

---

## Diagnostic Workflow

This procedure only uses data sources actually reachable by the investigating
agent in this environment: Prometheus metrics and Loki logs, both queried
through the Grafana MCP server (no direct database access, no raw Kafka
message-payload browsing tool is available here — do not attempt those).

### Step 1: Check Consumer Lag

**Objective:** Determine whether the DLQ growth is caused by the consumer
falling behind (capacity issue) rather than message-content rejection.

**Query (Prometheus, via Grafana):**
```
kafka_consumergroup_lag{topic="booking-events"}
```

**Decision:**
- **Lag >= 10 and climbing:** Consumer capacity is the likely root cause —
  skip to Step 3 (Capacity Root Cause), the message-content path in Step 2
  is unlikely to explain it.
- **Lag low/flat:** Consumer is keeping up; the DLQ growth is caused by
  specific messages being rejected, not backlog. Continue to Step 2.

### Step 2: Check Consumer Service Logs for Rejection Reason

**Objective:** Find the specific reason the consumer is rejecting messages
into the DLQ.

**Query (Loki, via Grafana):**
```
{container_label_com_docker_compose_service="booking-post-processing-service"}
```
Time range: the alert's firing time, ±10 minutes.

**Look for log lines matching these patterns, in priority order:**

| Log text contains | Root Cause | Category |
|---|---|---|
| `schema`, `version mismatch`, `deserialize` | Schema version mismatch between producer and consumer | DATA_CONTRACT |
| `timeout`, `connection`, `pool` | Downstream dependency (DB/broker) unavailable or slow | CONNECTIVITY |
| `null`, `required field`, `missing` | Invalid/incomplete message payload from producer | DATA_QUALITY |
| `permission`, `unauthorized`, `access denied` | Authorization/credential failure | AUTH |
| No matching error text found | Inconclusive from logs alone — report partial findings (lag status + absence of error logs) rather than guessing | — |

**Important:** If no log lines are found in the time window, state this
explicitly as a fact ("no error-level logs from booking-post-processing-service
in the alert window") rather than treating it as blocking further analysis —
this is itself diagnostic information (e.g., the fault may have already been
rolled back, or logs rotated past Loki's retention).

### Step 3: Capacity Root Cause (if Step 1 showed high lag)

**Lag severity reference:**

| Total Lag | Severity |
|---|---|
| 0-10 | Healthy |
| 11-100 | Minor |
| 101-500 | Lagging |
| 501-1000 | Severe |
| > 1000 | Critical |

Root cause in this branch: consumer throughput cannot keep up with producer
rate. No further log/message inspection needed — this conclusion follows
directly from the lag metric.

---

## Root Cause Output

State the root cause using only evidence actually collected in Steps 1-3
above. Do not invent entity IDs, database lookups, or message payload
contents that were not retrieved by an actual tool call — if a step's data
source came back empty, say so explicitly as part of the finding instead of
omitting it or guessing a plausible-sounding cause.

**Example — sufficient evidence:**
> Root Cause: Kafka schema version mismatch. booking-post-processing-service
> logs show repeated "schema version mismatch: expected v1, got v2" entries
> during the alert window; consumer lag was healthy (lag=3), ruling out a
> capacity issue.

**Example — insufficient evidence (acceptable outcome):**
> Investigation Status: Unable to determine root cause.
> Reason: Consumer lag was healthy (lag=2), and no error-level log lines
> from booking-post-processing-service were found in the alert's ±10 minute
> window via Loki. No further diagnostic data sources are available in this
> environment to inspect the rejected message's actual content.

---

## Remediation Matrix

| Root Cause Category | Immediate Action | Priority |
|---|---|---|
| Consumer capacity (lag) | Scale consumer instances horizontally | Critical |
| Schema version mismatch | Align producer/consumer schema version | Critical |
| Connectivity (DB/broker) | Check connection pool, network, broker health | Critical |
| Data quality (missing fields) | Add producer-side validation | High |
| Authorization failure | Verify service credentials/permissions | High |
