# Domain layer: five domains, one LangGraph subgraph

This note records the architecture boundary change of 2026-12-01 and what the code in
`src/concept_platform/domains/` does and does not implement. It is the repository-side
summary; the full Chinese working document (design rationale, platform citations, and the
C-1…C-16 correction log) stays with the delivery package.

## Boundary

| Layer | Implementation | Why |
| --- | --- | --- |
| Platform sequencing: brief freeze → candidates → engineering requests → reality check → expert approval → paper issuance | Deterministic code (`Orchestrator`) | An approval gate must not be a graph node that a model-controlled path can reach |
| Domain-to-domain dependency and fan-out | LangGraph subgraph (`domains/graph.py`) | The only part with genuine DAG structure and parallel independent work |
| Inside one domain agent | Plain function call through the shared `AgentExecutor` | One prompt, one structured output; a graph adds nothing |
| Engineering computation, rule adjudication, human approval | Existing deterministic components | Unchanged by this layer |

`graph.py` (v0.1) still holds the executable business-flow snapshot. Moving its platform
sequencing into plain code is the open item of this boundary change; it is not claimed here.

## Five domains mapped onto platform layers

| Industry domain | Platform technical layer | Note |
| --- | --- | --- |
| Body | Body & Exterior | 1:1; envelope, hard points, crash interfaces, closures |
| Cockpit | Cabin & UX | 1:1; occupant package, HMI, infotainment, comfort |
| Powertrain | Propulsion + Energy & Charging | 2:1 merge; in an EV these are one VCU/BMS concern |
| Chassis | Chassis | 1:1; suspension/steering/braking; by-wire is the ADAS precondition |
| ADAS/AD | ADAS & AD | 1:1; sensors, ODD, compute, regulation |

`E/E & Software` and `Thermal` are cross-domain foundations, not a sixth domain: every domain
reports its compute/network delta to E/E, and thermal load rides on the powertrain and cabin
handoffs.

Dependency chain (`domains/dependencies.py`, per-node cycle detection, pure functions):

```
body → cockpit → powertrain → chassis → adas   (adas also needs cockpit HMI)
```

## MVP scope

`MVP_DOMAINS = {cockpit, powertrain}` — cabin package and drive/energy, matching the phase-one
agent list. `body` runs as a **deterministic envelope assembly node**: the envelope is frozen
input plus model output, so no language model produces it. `chassis` and `adas` are not built
(`EXTENSION_DOMAINS`); `project_dependencies()` drops them from the dependency projection so
their absence cannot block a branch.

## What the code guarantees

- `ready_domains()` reads processed domains from `domain_status` keys, never from `coverage`: an
  upstream that ends `blocked`, `unknown`, or `FAIL` still counts as processed, so downstream
  branches are dispatched and mark themselves blocked. Reading `coverage` would strand them.
- `make_dispatch_node()` records one dispatch attempt per ready domain. A node that returns
  without writing a status leaves its domain ready, which the next round reports as a stall; the
  `halt` node then marks it `blocked` instead of re-dispatching forever.
- Upstream `blocked/FAIL` short-circuits downstream without a model call, and the reason chain is
  persisted.
- A model may propose `supported`; the backend downgrades it to `unknown` when a required handoff
  field is empty. A model can never produce `PASS` or `FAIL`.
- Evidence references are checked by the existing `AgentExecutor` against `EvidencePack.allowlist()`
  and `model_versions`, so the platform and the subgraph share one reference check, not two.
- Retrieval filtering (classification, market, frozen manifest, effective date) happens inside the
  provider. With `NullKnowledgeProvider` the allowlist is empty, so any evidence citation fails
  closed while engineering-result citations still work.

## Correction log carried into code

| ID | Correction |
| --- | --- |
| C-1 | MVP is cockpit + powertrain; Body/Chassis are extension items |
| C-2 | The envelope is frozen input, not an agent deliverable |
| C-3 | The three mapping fields need explicit reducers, or parallel branches overwrite each other |
| C-4 | Nodes fail closed and always write a status |
| C-5 | `model_refs` are checked against engineering result IDs, not against the evidence pack |
| C-6 | `powertrain` depends on `cockpit`; `chassis` depends on `body` |
| C-7 | Retrieval uses the task description, not the concept version |
| C-8 | Market comes from the brief, never hard-coded |
| C-9 | Prompt tests read `pack.status`, not a stale field name |
| C-10 | Enums are compared with `==`, because deserialized values may be plain strings |
| C-11 | The Orchestrator/subgraph contract is explicit (identity, thread id, write-back shape) |
| C-12 | Subgraph state carries project/concept identity and the model-version allowlist |
| C-13 | Evidence items carry `manifest_version` and `market`; `retrieve()` takes `as_of` |
| C-14 | One reference check (shared executor), not a second copy in the node |
| C-15 | The dependency graph is projected onto the domains actually built |
| C-16 | Deadlock detection is a dispatch budget, not an unreachable "never ready" test |

## Tests

`tests/test_domain_layer.py` covers the dependency chain and cycle rejection, ready-set semantics,
parallel merge, state contract strictness, null-provider behavior, retrieval filtering, hostile
evidence placement, dependency-ordered execution, envelope-blocked propagation, model failure,
out-of-pack citation rejection, handoff downgrade, MVP projection, and the dispatch-budget halt.
