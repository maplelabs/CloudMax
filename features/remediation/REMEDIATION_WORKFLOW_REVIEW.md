# Remediation Steps — Workflow Review & Implementation Plan

Source: PR #119 (`Add Remediation Steps tab with Remedy Agent for alerts and alert groups`), branch `feature/remediation-steps-tab`.

## Status

- Migration `c1d2e3f4a5b6_add_remediation_steps.py` rebased: `down_revision` changed from the stale `d2f6a8b1c4e7` to the current merged head `6aca1dea6791`. Verified with a real `alembic heads` run → single head (`c1d2e3f4a5b6`). Pushed to `feature/remediation-steps-tab`.
- Everything below is a **design review and plan only** — no feature code has been changed yet. Awaiting go-ahead before implementing.

---

## 1. AS-IS Workflow — what PR #119 actually does today

```mermaid
sequenceDiagram
    participant Orchestrator as Triage Orchestrator
    participant TJ as triage_job.py<br/>(individual alert)
    participant GTJ as group_triage_service.py<br/>(alert group)
    participant Remedy as RemedyAgent (LLM)
    participant DB as Postgres
    participant UI as Frontend

    rect rgb(235,245,255)
    Note over TJ: INDIVIDUAL ALERT PATH
    TJ->>Orchestrator: run investigation
    Orchestrator-->>TJ: final_analysis_content (RCA)
    TJ->>DB: triage.status = SUCCESS (commit #1)
    Note right of UI: UI can already show<br/>"Root Cause" tab now
    TJ->>DB: remediation_status = PROCESSING (new session, commit #2)
    TJ->>Remedy: generate_remediation_plan(RCA)
    Remedy-->>TJ: RemediationPlan + cost
    TJ->>DB: remediation_steps + status=SUCCESS (commit #3)
    Note right of TJ: RQ job doesn't return/<br/>free the worker until<br/>this finishes
    end

    rect rgb(255,240,235)
    Note over GTJ: ALERT GROUP PATH
    GTJ->>Orchestrator: run investigation
    Orchestrator-->>GTJ: final_analysis_content (RCA)
    GTJ->>Remedy: generate_remediation_plan(RCA)
    Note right of GTJ: Same function call,<br/>still building the<br/>return dict - BLOCKING
    Remedy-->>GTJ: RemediationPlan + cost
    GTJ-->>GTJ: return {root_cause, remediation_steps, ...}
    GTJ->>DB: triage_status=completed AND<br/>remediation_status=completed (ONE commit)
    Note right of UI: UI only sees "triage complete"<br/>once remediation ALSO finished
    end

    UI->>DB: GET /remediation-steps (polls)
```

```mermaid
flowchart TD
    A[Triage completes<br/>RCA generated] --> B{Individual alert<br/>or Group?}
    B -->|Individual| C[Commit triage=SUCCESS<br/>separate DB session]
    C --> D[Set remediation_status=PROCESSING]
    D --> E[Call RemedyAgent]
    E --> F[Save remediation_steps<br/>fold cost into triage]
    B -->|Group| G[Call RemedyAgent<br/>INLINE, same function]
    G --> H[Return RCA + remediation<br/>together]
    H --> I[ONE commit:<br/>triage_status=completed<br/>+ remediation_status=completed]
    F --> J[Frontend tab shows<br/>steps, risk badges,<br/>static 'needs approval' banner]
    I --> J
    J --> K[Human reads suggestion]
    K -.->|No actual action possible| L[Nothing — no approve/reject/<br/>execute/audit mechanism exists]
```

---

## 2. Critical review of this workflow

| # | Issue | Why it matters |
|---|---|---|
| 1 | **Group triage blocks on remedy generation**; individual triage doesn't | Groups take longer to show "complete" for no good reason — an extra LLM round-trip sits in the critical path only for groups. |
| 2 | **Duplicated orchestration logic** — the same "call RemedyAgent → handle errors → fold cost" sequence is hand-written twice (`triage_job.py` and `group_triage_service.py`) with different status vocabularies | Two places to fix every future bug; already diverged (see #3). |
| 3 | **Inconsistent status values**: individual uses the shared `Status` enum (`processing`/`success`/`error`); groups use ad-hoc strings (`pending`/`completed`/`failed`) | Fragile — `format_remediation_steps_response()` has to special-case both vocabularies, and nothing stops them drifting further apart. |
| 4 | **No actual approval workflow** — the UI shows a static "human approval required" banner, but there is no Approve/Reject button, no endpoint, no audit record of who reviewed what, and no "applied" state | This is the biggest functional gap. The feature currently *generates suggestions and displays them* — it doesn't yet implement the "approval" part its own name promises. Today it's equivalent to "read-only AI notes," which may be fine as a V1, but worth being explicit that it's not yet a workflow. |
| 5 | **Remediation data is a single overwritable JSONB blob**, not a history | Every re-triage overwrites the previous remediation plan — no way to see what was suggested last time, compare, or know if a step was ever acted on. |
| 6 | **No way to manually regenerate** if the agent fails or evidence changes, short of re-running the entire triage | Minor UX gap but a real one — remedy generation is the cheapest part of triage, re-running the whole investigation to retry it is wasteful. |
| 7 | **This is an unconditional LLM call on every single triage**, with no feature flag | No way to turn it off if cost becomes a concern, unlike `chaos_system_enabled`-style toggles already used elsewhere in this codebase. |
| 8 | **Zero automated test coverage** | New agent, 2 endpoints, 2 DB columns, 2 components — nothing is regression-tested. |

**The good news:** this codebase already has a proven pattern for exactly this shape of problem — `triage_evaluation/evaluation_job.py`. It's a separate RQ queue, enqueued right after triage success, with its own status lifecycle and retry-if-not-ready logic. Remediation generation should follow the same pattern instead of being inlined into the triage job itself.

---

## 3. Recommended (TO-BE) Workflow

```mermaid
sequenceDiagram
    participant TJ as triage_job.py
    participant GTJ as group_triage_job.py
    participant Q as RQ Queue:<br/>"triages_to_remediate"
    participant RJ as remediation_job.py<br/>(new, mirrors evaluation_job.py)
    participant Remedy as RemedyAgent
    participant DB as Postgres
    participant UI as Frontend
    participant User as SRE / Approver

    TJ->>DB: triage.status = SUCCESS (commit)
    TJ->>Q: enqueue_remediation_job(subject_type=ALERT, id)
    Note right of TJ: Worker is free immediately

    GTJ->>DB: group.triage_status = completed (commit)
    GTJ->>Q: enqueue_remediation_job(subject_type=GROUP, id)
    Note right of GTJ: Same call, same queue -<br/>one shared code path

    Q->>RJ: pick up job
    RJ->>DB: remediation_status = Status.PROCESSING
    RJ->>Remedy: generate_remediation_plan(RCA)
    Remedy-->>RJ: RemediationPlan + cost
    RJ->>DB: INSERT remediation_plans row<br/>(versioned, FK to triage/group)
    RJ->>DB: remediation_status = Status.SUCCESS<br/>(same Status enum, both subject types)

    UI->>DB: GET /remediation-steps (polls, now consistent everywhere)
    User->>UI: Approve / Reject step(s)
    UI->>DB: POST .../remediation-steps/{step_id}/approve
    DB-->>DB: record approved_by, approved_at
    User->>UI: (optional) Regenerate
    UI->>Q: POST .../remediation-steps/regenerate
```

```mermaid
flowchart TD
    A[Triage completes<br/>individual OR group] --> B[enqueue_remediation_job<br/>ONE shared function]
    B --> C[RQ: triages_to_remediate queue]
    C --> D[remediation_job.py<br/>mirrors evaluation_job.py pattern]
    D --> E[Status.PROCESSING<br/>same enum for alert + group]
    E --> F[RemedyAgent generates plan]
    F --> G[INSERT into remediation_plans table<br/>versioned, not overwritten]
    G --> H[Status.SUCCESS / Status.ERROR]
    H --> I[Frontend: Remediation tab]
    I --> J{Human reviews}
    J -->|Approve| K[POST /approve<br/>records approver + timestamp]
    J -->|Reject| L[POST /reject<br/>records reason]
    J -->|Needs rework| M[POST /regenerate<br/>new versioned row, same table]
    K --> N[remediation_plans.status = approved<br/>audit trail complete]
```

---

## 4. Implementation Plan (phased)

**Phase 1 — Fix the architecture (land with this PR or immediately after)**
- New `core/backend/src/triage_remediation/remediation_job.py`, modeled directly on `evaluation_job.py`: own RQ queue (`triages_to_remediate`), own `enqueue_remediation_job(subject_type, subject_id)` helper used by **both** `triage_job.py` and `group_triage_job.py` — deletes the duplicated inline logic in both places.
- Normalize `alert_groups.remediation_status` to use the same `Status` enum values as `triages.remediation_status` (small migration: convert existing string column values, or switch to the same enum type).
- Add unit tests: `RemedyAgent` parsing/error handling, `format_remediation_steps_response` branches, new endpoints' 200/404/empty cases, migration upgrade/downgrade.

**Phase 2 — Make "approval" real**
- New `remediation_plans` table: one row per generation (versioned), FK to `triage_id` or `alert_group_id`, columns for `status`, `approved_by`, `approved_at`, `rejected_reason`.
- New endpoints: `POST /remediation-steps/{id}/approve`, `/reject`.
- Frontend: Approve/Reject buttons replacing the static banner, with an audit trail (who approved, when).

**Phase 3 — Operational polish**
- `POST /remediation-steps/regenerate` for manual retry without a full re-triage.
- Separate `remediation_tokens_used` / `remediation_price_usd` columns so Overview stats can break out RCA cost vs. remediation cost.
- A feature flag (`remediation_generation_enabled` in `app_config`, same pattern as `chaos_system_enabled`) to disable automatic generation if cost becomes a concern.

---

## Open decision for go-ahead

Which phases should be in scope before implementation starts:
- Phase 1 only (unblock PR #119 cleanly, fix architecture/consistency issues), or
- Phase 1 + Phase 2 together (since "approval" is in the feature's own name and currently unimplemented).
