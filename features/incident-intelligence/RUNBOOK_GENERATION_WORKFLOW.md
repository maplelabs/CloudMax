# Runbook Generation, Dedup & Review — Full Functional Workflow

This supplements `FUNCTIONAL_WORKFLOW.md` with a single end-to-end diagram of everything that
happens to a runbook from "root cause found" to "approved library entry" to "flagged stale,"
including a **newly found second dead-code path** discovered while drawing this out (added to
`TECHNICAL_SPEC.md` §3/§6 and `IMPLEMENTATION_PLAN.md` Phase 3/7 below).

## Historical finding (now resolved upstream — re-verified against the live branch tip)

**Update**: this section originally documented two competing implementations found at commit
`1c3325dc`. Re-checking the live branch tip (`ebd02869`) for this recursive review pass: the
dead path described below (`create_runbook_draft` and the five helper functions it depended on)
**no longer exists in the codebase at all** — it was removed, almost certainly by
`1e7af056 "Revert runbook-draft-generation feature (#101, #105)"` landing on `main` and then
flowing into this branch via the later merge. `grep` for every one of these symbol names across
`core/backend/src` on the live tip returns zero matches, anywhere, including tests. **This means
`IMPLEMENTATION_PLAN.md` Phase 3 step 0 and `TECHNICAL_SPEC.md` §6's "dead code" bullet are now
no-ops** — nothing to delete, nothing to run tests against after deleting. Only Phase 7's dead
*schema* items (`incident_outbox_events`, the `async_workers/runbook_proposal_job.py` shim, the
scheduler reference) are still present on the live branch and still need the planned deletion —
verified separately, unaffected by this correction.

Original finding, kept as historical record of what commit `1c3325dc` looked like and why this
must not be reintroduced by a future rebase:

While tracing the full runbook-generation code path for this diagram,
`core/backend/src/server/services/runbook_generation.py` at `1c3325dc`
contained **two independent, never-reconciled implementations**:

| | `create_runbook_draft()` (dead) | `create_runbook_proposal_from_incident()` (live) |
|---|---|---|
| Trigger | Never called from anywhere except its own tests | Called from `POST /{incident_id}/runbook-proposals` (manual button only, today) |
| Input | Raw `root_cause_summary` **free text**, matched via regex for `**Root Cause**: ...` (the *pre-#118* prompt format) | A `resolved` incident with `rca_verified=True` (structured RCA fields) |
| Dedup method | `find_similar_runbooks()` — lexical/keyword Jaccard + containment scoring, SQL `ILIKE` pre-filter, threshold **0.35** | Embedding cosine similarity against active non-draft runbooks, threshold **0.8** |
| Human verification gate | None — keys off any alert/group text | Requires `incident.status == "resolved"` (currently unreachable — see `FUNCTIONAL_WORKFLOW.md` gap #5) |
| Output | A `RunbookDBModel` row directly, `is_draft=True` | A `RunbookProposalDBModel` row feeding `/runbooks/review` |
| Reachable today? | **No — confirmed zero call sites outside tests** (`git grep create_runbook_draft` → only `runbook_generation.py`'s own definition and `test_runbooks.py`) | Yes, via the manual button |

`create_runbook_draft` also expects the regex marker `**Root Cause**:` in free text — a format
that only exists when the orchestrator's *old* prompt template is in effect. Under this plan's
flag-gated design (`TECHNICAL_SPEC.md` §1.1), that format is exactly what's restored when
`incident_intelligence_enabled` is OFF — so even if someone wired `create_runbook_draft` up
later, it would silently stop matching anything the moment the flag is turned ON and the JSON
RCA contract takes over. It is confirmed abandoned, not a second valid path, and must be
**deleted**, not merged alongside the live path. Updated plan:

- `TECHNICAL_SPEC.md` §6's "delete `create_runbook_draft` etc." bullet is now informational only
  (already gone, see update above) — kept so a reader understands why no such code exists in
  the current tree rather than wondering if this plan missed it.
- `IMPLEMENTATION_PLAN.md` Phase 3 step 0 is now a verification step, not a deletion step:
  confirm (via the same grep used above) that none of these symbols have resurfaced — e.g. via
  a bad rebase re-merging an old commit — before starting the live auto-proposal work in the
  same file. Phase 7 is unaffected: it still handles the dead *schema* (`incident_outbox_events`)
  and the retired `runbook_proposal_job.py` shim, both still genuinely present on the live
  branch.

---

## Full lifecycle diagram (TO-BE, after this plan's fixes)

> **Corrected after stakeholder review of this diagram**: the original draft of this flowchart
> gated proposal generation on `incident.status == "resolved"`, matching PR #118's existing
> guard. That guard only becomes true via a human clicking "Mark as Resolved" — so an
> auto-trigger firing right after RCA completion (before any human has acted) would hit that
> guard and fail every time. Per the decoupling decision in `TECHNICAL_SPEC.md` §3.0, the guard
> is relaxed and incident resolution is removed from this path entirely — resolution now only
> matters for `_similar_incidents` (shown separately, lower in this diagram).

```mermaid
flowchart TD
    subgraph TRIAGE["Triage completes (flag ON)"]
        A[Orchestrator returns structured RCA JSON] --> B[parse_structured_rca]
        B -->|malformed JSON| B1[Log error, incident_intelligence_status=ERROR<br/>Triage stays SUCCESS - no impact]
        B -->|valid| C[update_incident_rca<br/>incidents row: root_cause_summary,<br/>evidence, confidence_level/reasoning,<br/>resolution_steps, embedding]
    end

    C --> D{confidence_level?}
    D -->|High| E[maybe_auto_propose_runbook<br/>AUTOMATIC - fires immediately,<br/>no resolution needed]
    D -->|Medium/Low| F[Incident sits in UI.<br/>Engineer sees Generate proposal<br/>button, clicks manually - works<br/>on ANY incident, resolved or not]
    F --> E

    E --> G[create_runbook_proposal_from_incident]
    G -->|guard RELAXED - Phase 3 step 1| G0{root_cause_summary AND<br/>confidence_level present?}
    G0 -->|No| G1[ValueError - RCA not yet available]
    G0 -->|Yes| H[LLM drafts Markdown runbook:<br/>Overview / Symptoms / Diagnosis Steps /<br/>Resolution Steps / Verification<br/>grounded ONLY in this incident's RCA data]

    H --> I[embed_text of problem_summary]
    I --> J[Cosine similarity search vs<br/>active, non-draft runbooks]
    J --> K{similarity >= 0.8?}
    K -->|Yes| L[proposal_type = UPDATE<br/>target = closest runbook<br/>content_diff = unified diff<br/>base_version_number = target's latest version]
    K -->|No| M[proposal_type = NEW<br/>no target, no diff]

    L --> N[RunbookProposalDBModel<br/>status = pending]
    M --> N

    N --> O["/runbooks/review queue (existing UI)"]
    O --> P{Reviewer action}
    P -->|Approve| Q[approve_runbook_proposal<br/>re-validates base_version_number<br/>+ previous_content not stale - 409 if so]
    P -->|Edit and Approve| Q2[Same endpoint, edited title/content<br/>substituted before versioning]
    P -->|Reject| R[reject_runbook_proposal<br/>optional reason stored<br/>needs_review cleared if REVIEW-type]

    Q --> S[append_runbook_version<br/>retry-on-IntegrityError - Phase 8]
    Q2 --> S
    S --> T[runbooks table updated:<br/>content, is_draft=False,<br/>last_verified_deployment_count reset]
    T --> U[(Approved runbook library)]

    U --> V[search_in_knowledge_base_async<br/>during a LATER alert investigation]
    V --> W{LLM selects this<br/>runbook as relevant?}
    W -->|Yes| X[record_runbook_usage<br/>event_type=investigation - Phase 6<br/>usage_count++, last_used_at=now]
    W -->|No| Y[No usage event]

    X --> Z[scan_runbooks_for_review_async<br/>daily job, unchanged]
    T -. also feeds .-> Z
    Z --> AA{Unused 90+ days<br/>OR deployment drift<br/>>= threshold?}
    AA -->|Yes| AB[create_runbook_review_proposal<br/>ON CONFLICT DO NOTHING - Phase 8<br/>proposal_type = REVIEW]
    AA -->|No| AC[No action]
    AB --> O

    AD[Separately, independently:<br/>engineer clicks Mark as Resolved<br/>on RootCauseTab/GroupRootCauseTab] --> AE[resolve_incident:<br/>status=resolved, rca_verified=True]
    AE -. only affects .-> J2["_similar_incidents query (Req. 4)
    used as RCA prompt context for
    LATER, unrelated alerts"]
    C -. does NOT gate .-> AD

    classDef dead fill:#f8d7da,stroke:#c0392b,color:#58151c;
    classDef auto fill:#d4edda,stroke:#2e7d32,color:#1b3a1e;
    classDef manual fill:#fff3cd,stroke:#b8860b,color:#5c4700;
    classDef resolve fill:#e2e3ff,stroke:#4b4ba3,color:#1f1f5c;
    class E,G,H,I,J,K,L,M auto;
    class F manual;
    class AD,AE,J2 resolve;
```

**Legend:** green = automatic (this plan's new behavior, High confidence only, independent of
resolution); yellow = existing manual trigger (unchanged, kept for Medium/Low, now also works
on resolved incidents); purple = the separate, human-only resolution flow, which feeds
*only* the similar-incidents RCA context (Requirement 4) and has **no effect** on runbook
proposal generation above it. The dead `create_runbook_draft` / `find_similar_runbooks` path is
intentionally **not shown** in this diagram — it's being deleted, not merged into the flow.

---

## Remediation integration (gap found when the user asked about it)

Tracing this diagram surfaced a third gap: **remediation approval and runbook generation were
completely disconnected.** `incident.resolution_steps` (what the runbook prompt uses) comes
straight from the orchestrator's own RCA JSON — the same call that found the root cause — and
is set before any human looks at it. The actual human-reviewed procedure
(`RemediationStepApproval`, Approve/Edit/Reject, full audit trail) was never read by
`create_runbook_proposal_from_incident()` at all.

```mermaid
flowchart TD
    C[incident.resolution_steps set<br/>from orchestrator's own RCA JSON<br/>-- NEVER reviewed by a human] --> D{confidence_level == High?}

    RT[Separately: RemedyAgent attempts<br/>triage_record.remediation_steps] --> RA{remediation_status<br/>re-checked fresh each call}
    RA -->|None or ERROR - Mode A| D
    RA -->|QUEUED / PROCESSING / SUCCESS - Mode B| RB[Human reviews RemediationStepsTab /<br/>GroupRemediationStepsTab:<br/>Approve / Edit / Reject per step]
    RB --> RC{Any step APPROVED?}

    D -->|Mode A, High| E[maybe_auto_propose_runbook<br/>called from incident-sync job AND<br/>approval endpoint - whichever fires 2nd wins]
    RC -->|Yes, AND confidence==High| E
    RC -->|No approvals yet, or rejected| RD[No auto-proposal.<br/>Manual Generate proposal button<br/>still available as override]

    E --> G[create_runbook_proposal_from_incident]
    G --> GP[Prompt built with TWO labeled sections:<br/>1. AI-suggested resolution steps - from RCA, unreviewed<br/>2. Human-approved remediation steps - from RemediationStepApproval,<br/>   or 'None have been approved yet']
    RC -. feeds approved step text .-> GP

    classDef gap fill:#f8d7da,stroke:#c0392b,color:#58151c;
    classDef fix fill:#d4edda,stroke:#2e7d32,color:#1b3a1e;
    class C gap;
    class RB,RC,GP,RD fix;
```

- **Mode A** (remediation generation disabled for this triage): nothing changes from the
  earlier diagram — auto-proposal still fires right after RCA completion, gated on confidence
  alone, since there's no remediation signal to wait for.
- **Mode B** (remediation generation enabled): auto-proposal additionally requires at least one
  approved remediation step, not just confidence alone. This means a High-confidence incident
  with remediation enabled but no steps ever approved will **never** get an automatic runbook
  proposal — only the manual button remains, which is the intended behavior (don't draft a
  runbook around an unreviewed procedure). (**Corrected below**: the trigger is *not*
  approval-endpoint-only — see the race-condition bullet immediately following this one.)
- Regardless of mode, the generated prompt **always** shows both the raw RCA-suggested steps
  and (if any) the approved remediation steps as two distinct, clearly labeled blocks — the
  reviewer in `/runbooks/review` can see exactly which parts of the draft came from an
  unreviewed LLM guess versus a human-approved procedure.
- **Race-condition correction**: approval can happen *before* RCA parsing finishes (nothing
  prevents a reviewer from approving a remediation step while the separate incident-intelligence
  job is still running). An approval-endpoint-only trigger would miss that ordering, since
  `confidence_level` isn't set yet at approval time and nothing would re-check it later. The
  real trigger is therefore called from **both** the incident-sync job (RCA-completion) and the
  approval endpoint, covering both orderings — see `TECHNICAL_SPEC.md` §9.2 and
  `IMPLEMENTATION_PLAN.md` Phase 4 step 4.
- **`remediation_status == ERROR` is Mode A, not Mode B**: if the Remedy Agent itself failed,
  there's no plan and never will be a step to approve — treating that as Mode B would
  permanently strand a High-confidence incident with no way to ever auto-propose.
- **Second race condition found, one level up (commit-ordering, not call-ordering)**: all of the
  above assumes `maybe_auto_propose_runbook()` can reliably read `triage_record.remediation_status`
  to tell Mode A from Mode B. Checked against the actual code
  (`triage_job.py:339-363`): `enqueue_remediation_job()` is called **before**
  `remediation_status = Status.QUEUED` is even assigned, let alone committed. Since this plan's
  own Phase 2 positions `enqueue_incident_sync_job()` *before* that whole block, the
  incident-sync job would almost always run first and read `remediation_status` as still
  `NULL` — permanently misclassifying Mode B incidents as Mode A. Fix: `remediation_status`
  must be computed and committed **before** either job is enqueued, as its own write (see
  `TECHNICAL_SPEC.md` §1.2 and `IMPLEMENTATION_PLAN.md` Phase 2 step 2). This is a prerequisite
  for Mode B to ever actually engage, not an optional hardening step.

(Phase sequencing for the dead-code deletion vs. the live auto-proposal work is now folded
directly into `IMPLEMENTATION_PLAN.md` Phase 3 step 0, and dead-schema removal is Phase 7 —
see that file for the current, authoritative phase numbers rather than duplicating them here.)
