# VW China AI Concept Platform — Control Plane

LangGraph control-plane framework for the auditable flow from confirmed brief through candidates, specialist analysis, engineering computation, deterministic rules, expert approval, and report issuance.

This repository contains orchestration software only. Engineering models, validated datasets, business rules, and approval roles must be supplied by their owners.

## Architecture boundary (2026-12-01, v0.2)

LangGraph is confined to one place: the five-domain Layer Agent subgraph in `src/concept_platform/domains/`. Platform-level sequencing stays deterministic code, so the approval gate can never be relocated into a graph node by accident.

- `domains/dependencies.py` holds the industry five-domain chain (body envelope → cabin/powertrain → chassis → ADAS) as pure functions with cycle detection. `project_dependencies()` projects the chain onto the domains actually built in this phase, so an upstream that is not implemented cannot block a branch forever.
- `domains/state.py` is a separate, narrower state contract: identity, frozen manifest, retrieval query, and three identifier maps. It never carries evidence prose or proposals.
- `domains/knowledge.py` is the only external knowledge interface. `NullKnowledgeProvider` is the phase-one implementation; `CatalogKnowledgeProvider` is an in-memory fixture that applies classification, market, manifest, and effective-date filtering on the retrieval side, exactly where production filtering must live.
- `domains/prompts.py` keeps the invariant policy block and the retrieved-evidence block strictly separated, with the reminder that no retrieved text may change the rules placed after the evidence.
- `domains/nodes.py` fails closed: upstream `blocked/FAIL` propagates without a model call, a `supported` claim with an empty handoff is downgraded to `unknown` by the backend, and any exception still writes a status so the graph cannot deadlock.
- `domains/graph.py` adds a `dispatch` join point that records one dispatch attempt per ready domain, plus a `halt` guard: a node that returns without writing a status is detected on the next round instead of being re-dispatched forever, and the unprocessed set is marked `blocked`.

`graph.py` (v0.1) remains the executable snapshot of the business data flow. Migrating its platform sequencing out of LangGraph into plain code is the remaining step of the boundary change; this repository does not claim that migration is finished.

## Stage 1: skeleton and configuration

- Python 3.11+, Pydantic v2, LangGraph, PostgreSQL checkpointer, Celery/Redis, and object storage dependencies are pinned in `pyproject.toml`.
- Runtime settings are validated in `src/concept_platform/config.py`. Production requires S3-compatible storage and does not permit disabling checks.
- The three worker queues are `agents`, `engineering`, and `documents`.
- Retry ownership is fixed to Outbox `fencing_token`; configuration rejects nonzero LangGraph retries so the responsibility cannot move accidentally.
- Observability defaults to the self-hosted event-table path. Optional Langfuse configuration is self-hosted only; LangSmith SaaS is not used.
- `RunState` is restricted to the eight contracted control-plane fields. The graph snapshot follows MD §5; `request_engineering_run` remains an in-node tool interface, not a graph node.
- All model-backed work uses the shared `AgentExecutor`, versioned Pydantic `AgentDefinition`, and provider-neutral async adapter contract. Missing model registrations return `BLOCKED`; proposal schemas cannot produce `PASS` or `FAIL` statuses.
- M.I.R.A. draft and frozen Brief bodies are immutable content-addressed artifacts. Clarification and confirmation resume through LangGraph interrupts; state stores only the artifact references and version hashes.
- Front-stage `description_agent` and `idea_agent` produce detailed, individually versioned vehicle-design artifacts. Description confirmation and idea selection are LangGraph interrupts; the selected idea brief is passed verbatim to the layer fan-out. The Orchestrator starts the `layer_agent → conflict_check → property_agent → reality_check` chain; `FAIL`/`BLOCKED` returns to the Orchestrator.
- The graph reserves a deterministic `conflict_check` node after the layer fan-out and a `user_review` stage with on-demand `property_check`/`rule_check` routes. Domain tool calls inside `layer_agent` run concurrently and are reduced to one node status in deterministic tool-call order.
- All eight domain tools and eight property rubrics are registered. `conflict_rules.yaml` is evaluated by a typed, allowlisted AST interpreter (no `eval`); every rule produces a detailed evaluation with inputs, deviation, reason and regeneration, and the conflict report is a content-addressed artifact.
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
<<<<<<< HEAD
11. Detailed description/idea artifacts with confirmation and selection interrupts
12. Concurrent layer fan-out with conflict-check and user-review slots
13. Eight domain tools, eight property rubrics and YAML-driven conflict/rule checking
=======
11. Five-domain Layer Agent subgraph, knowledge interface, and domain contract tests (`domains/`)
>>>>>>> d365b202b749fe0a5cd2b5393d2427df3f552135
