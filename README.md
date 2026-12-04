# VW China AI Concept Platform — Control Plane

LangGraph control-plane framework for the auditable flow from confirmed brief through candidates, specialist analysis, engineering computation, deterministic rules, expert approval, and report issuance.

This repository contains orchestration software only. Engineering models, validated datasets, business rules, and approval roles must be supplied by their owners.

## Layer Agent standard (2026-12-02, v0.2)

There is one domain standard: five design-domain LLM tools (`body`, `powertrain`,
`cabin`, `chassis`, `adas`) plus the `ee` cross-domain foundation behind the shared
`AgentExecutor`. `powertrain` merges propulsion, battery/energy and thermal scope;
`ee` is not counted as one of the five design domains and covers zonal architecture,
compute, network, OTA and redundancy.
The Layer Router runs once per initial Layer Agent call. Selected tools are ordered
into dependency waves (`body`/`ee` → `cabin` → `powertrain` → `chassis` → `adas`);
tools in one wave run concurrently, and each downstream wave receives structured
`upstream_handoffs` built from earlier claims. Each tool returns a `LayerAssessment`
with structured `claims`; citing an upstream fact requires a claim whose subject is
`upstream:<upstream subject>` with the identical value, and the backend rejects
fabricated, rewritten or foreign-domain references, turning the tool `BLOCKED`.
`conflict_check` evaluates those claims against
`docs/agent-knowledge/conflict_rules.yaml` with an AST allowlist (no `eval`),
writes a rule-level report, and sends only the implicated domains back for a
targeted revision carrying the conflict reason and the previous claims. The loop
is bounded; unresolved cases become `OPEN_CONFLICT` instead of silently passing.

Platform sequencing stays in `graph.py`; the multi-concept orchestrator reuses the
same layer → conflict → property → reality chain for each concept.

## Stage 1: skeleton and configuration

- Python 3.11+, Pydantic v2, LangGraph, PostgreSQL checkpointer, Celery/Redis, and object storage dependencies are pinned in `pyproject.toml`.
- Runtime settings are validated in `src/concept_platform/config.py`. Production requires S3-compatible storage and does not permit disabling checks.
- The three worker queues are `agents`, `engineering`, and `documents`.
- Retry ownership is fixed to Outbox `fencing_token`; configuration rejects nonzero LangGraph retries so the responsibility cannot move accidentally.
- Observability defaults to the self-hosted event-table path. Optional Langfuse configuration is self-hosted only; LangSmith SaaS is not used.
- `RunState` is restricted to the eight contracted control-plane fields. The graph snapshot follows MD §5; `request_engineering_run` remains an in-node tool interface, not a graph node.
- All model-backed work uses the shared `AgentExecutor`, versioned Pydantic `AgentDefinition`, and provider-neutral async adapter contract. Missing model registrations return `BLOCKED`; proposal schemas cannot produce `PASS` or `FAIL` statuses.
- M.I.R.A. draft and frozen Brief bodies are immutable content-addressed artifacts. Clarification and confirmation resume through LangGraph interrupts; state stores only the artifact references and version hashes.
- Front-stage `description_agent` and `idea_agent` produce detailed, individually versioned vehicle-design artifacts. Description confirmation and idea selection are LangGraph interrupts; the selected idea brief is passed verbatim to the layer fan-out. The Orchestrator starts the `layer_agent → conflict_check → property_agent → reality_check` chain; `REGENERATE` loops directly back to `layer_agent`, while `FAIL`/`BLOCKED` returns to the Orchestrator.
- The graph reserves a deterministic `conflict_check` node after the layer fan-out and a `user_review` stage with on-demand `property_check`/`rule_check` routes. Domain tool calls inside `layer_agent` run in dependency waves with wave-internal concurrency; the handoff ledger is frozen in coverage so targeted regeneration reuses upstream facts without re-running them, and tool statuses reduce to one node status in deterministic tool-call order.
- All five design-domain tools plus the E/E foundation, and eight property rubrics, are registered. `conflict_rules.yaml` is evaluated by a typed, allowlisted AST interpreter (no `eval`); every rule produces a detailed evaluation with inputs, deviation, reason and regeneration, and the conflict report is a content-addressed artifact.
- Outbox events have stable idempotency keys, and worker claims are fenced by monotonic lease tokens. Celery is configured with only the three selected queues; automatic task retries are disabled so Outbox fencing owns retry semantics. Audit events reject update/delete/truncate.
- Engineering Core accepts only registered typed model adapters. Its numerical results are immutable object-store artifacts; the graph and queues carry identifiers. Engineering requests are Outbox events and resumed only after the fenced completion is persisted.
- Reality Check loads approved, snapshot-bound rules filtered by project, market, vehicle family, effective date, and permissions. Its typed operators have no dynamic expression evaluation; hard failures dominate and missing inputs remain `UNKNOWN`.
- Approval thread IDs hash the run ID, concept version, evaluation version, evidence manifest hash, and sorted model/rule versions. Expert approval and objection records are separate immutable artifacts and append-only database rows.
- Concept Paper inputs must match the exact approval package digest before the shared AgentExecutor is called. Uncited claims and summaries are kept in review items. Report issuance rechecks the approval, package digest, and version bundle.
- `build_graph` accepts concrete service-backed node overrides; the repository does not invent production engineering models, datasets, rule catalogs, evidence, or approval roles.

## Local setup

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
Copy-Item .env.example .env
pytest -q
```

Development defaults target local object storage and the mock ProviderAdapter. Production should start from `.env.prod.example`; database and Redis URLs must be supplied by the deployment secret manager, and object storage must use a private S3-compatible bucket. Production rejects local storage and default local database/Redis credentials.

Before serving graph runs, call `setup_control_plane_schema(connection_pool)` once from `concept_platform.database`. It applies the Outbox, audit, approval, and versioned rule tables in a single PostgreSQL transaction.

The sole retry owner is Outbox fencing: Celery automatic retries are disabled and `LANGGRAPH_NODE_RETRIES=0`. When a graph node replays after a crash, its stable idempotency key returns the existing Outbox event; a persisted completion is resumed by reference. The append-only event table is the audit trail; LangGraph checkpoints are for workflow recovery.

## Acceptance gates

Run the contract suite and static checks:

```powershell
python -m pytest -q
ruff check .
```

The suite covers graph node/edge snapshots, fixed state keys and statuses, M.I.R.A. interrupt/freeze, provider and backend scope checks, repeated Outbox delivery, engineering BLOCKED/UNKNOWN behavior, rule ACL and snapshot filtering, four version invalidation dimensions, approval rejection, and issuance rechecks. PostgreSQL, Redis, S3/MinIO, Langfuse, business model adapters, evidence catalogs, and human approval identities require deployment-provided integrations and are not replaced by local success simulations.

## Implemented control-plane sequence

1. Skeleton and configuration
2. RunState, checkpointer, and graph skeleton
3. Shared agent runtime and backend validation
4. M.I.R.A. clarification and Brief freeze
5. Innovator fan-out and idempotent Outbox
6. Independent Engineering Core queue
7. Typed Reality Check rules
8. Version-bound expert approval
9. Concept Paper and issuance recheck
10. Acceptance matrix and dev/prod separation
11. Detailed description/idea artifacts with confirmation and selection interrupts
12. Dependency-wave layer fan-out with a validated upstream-handoff contract, conflict-check and user-review slots
13. Five design-domain tools plus the E/E foundation, eight property rubrics and YAML-driven conflict/rule checking
