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

## Knowledge bridge

`docs/agent-knowledge/` is authored per engineering domain (`interior`, `drive`, `energy`,
`ee`, `thermal`); the subgraph speaks car domains. `domains/agent_knowledge.py` holds the single
translation table (`KNOWLEDGE_DOMAIN_MAP`) and a parser that turns every `##`/`###` section into
one citable `EvidenceItem`.

| Authoring pack | Subgraph domain |
| --- | --- |
| `01-body-exterior.md` | `body` |
| `02-cabin-ux.md` (`interior`) | `cockpit` |
| `03-chassis.md` | `chassis` |
| `04-propulsion.md` (`drive`) + `05-energy-charging.md` (`energy`) | `powertrain` |
| `06-ee-software.md`, `07-thermal.md`, `00-conflict-protocol.md` | `shared` |
| `08-adas-ad.md` | `adas` |

- Source ids stay readable (`AK-interior#2.1`, `AK-thermal#3`) so a report can cite them directly.
- These packs are **static knowledge**, so their items carry
  `manifest_version = ANY_MANIFEST_VERSION`; a new input snapshot must not filter out a rule that
  never depended on it.
- Cross-cutting packs get a reserved share of `top_k` (`shared_quota`). Without the reservation a
  domain with enough local sections crowds them out, and the cockpit node would never see the
  thermal constraint it is supposed to hand over.
- `09-property-rubrics.md`, `README.md`, and `conflict_rules.yaml` are excluded on purpose: the
  first belongs to the property agent, the second is an index, the third is rule data for a
  deterministic conflict node, not citable prose.
- A missing pack raises `FileNotFoundError`. A silently skipped pack is indistinguishable from
  "no rule applies", which is the one failure an evidence pipeline must not fake.

## MVP assembly

`domains/mvp.py` is the only place that turns the subgraph into a platform node:

- `MVP_ACTIVE_DOMAINS = {body, cockpit, powertrain}`; `build_mvp_executor()` registers one agent
  definition per LLM-backed domain and skips `body`, which is deterministic.
- There is **no LLM router**. With two real domains the scope is known from the frozen brief, so
  routing would add a non-reproducible decision and a way to drop a domain silently. Extension
  domains can reintroduce routing in front of this node.
- `make_mvp_layer_agent_node()` returns a drop-in `layer_agent` node. `graph.py` accepts node
  overrides, so platform topology and edges are untouched.
- Any assembly or invocation failure (missing identity, exhausted recursion, raising checkpointer)
  is reported as `FAIL` with the error type, never raised into the platform graph.

## The legacy layer node now follows the same contract

`layer_agents.py` used to forbid every cross-domain reference, which contradicted the handoff
contract and the ownership table in `docs/agent-knowledge/00-conflict-protocol.md` §4
("adas 引用算力/带宽", "thermal 据此校核热负荷"). Prompt wording alone could not fix it: the node
dispatched all domains with one `asyncio.gather`, so a consumer ran before any upstream existed and
could only invent the value it was told to cite.

Four changes make the rule enforceable:

- **Dependencies are derived, not duplicated.** `HANDOFF_DEPS` projects the five-domain chain onto
  tool names through `KNOWLEDGE_DOMAIN_MAP`; `ee` and `thermal` are cross-cutting bases, so they
  declare no upstream and nobody declares them.
- **Dispatch is wave-ordered.** `plan_tool_waves` is a pure function: a tool joins the earliest wave
  whose upstreams (restricted to the tools this run calls) have already finished. An upstream the
  router did not select is projected away instead of deadlocking its consumers.
- **The handoff is structured.** Downstream agents receive `upstream_handoffs` built from claims and
  property impacts only. `summary` is excluded on purpose: handing over prose invites a consumer to
  quote a sentence as a measured value.
- **The backend enforces it.** A claim whose subject is `upstream:<subject>` must match a value handed
  over this round; a claim that writes another domain's subject directly is rejected even when the
  number matches. Both fail closed as `BLOCKED` with the reason in the trace.

Cost: a full eight-domain run is five waves instead of one, so wall-clock latency grows with chain
depth. The MVP scope (cockpit + powertrain) is two waves.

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
| C-17 | Market comes from `coverage.market`, falling back to an assembly parameter (default `CN`); the node never hard-codes it |
| C-18 | The legacy layer node forbade all cross-domain use; the ban is replaced by the handoff contract (derived dependencies, wave dispatch, structured payload, backend reference check) |

## Tests

`tests/test_domain_layer.py` covers the dependency chain and cycle rejection, ready-set semantics,
parallel merge, state contract strictness, null-provider behavior, retrieval filtering, hostile
evidence placement, dependency-ordered execution, envelope-blocked propagation, model failure,
out-of-pack citation rejection, handoff downgrade, MVP projection, and the dispatch-budget halt.

`tests/test_agent_knowledge.py` covers the domain translation table, section numbering and heading
paths, unique citable ids, the manifest wildcard, the reserved cross-cutting share, per-domain
affinity, local-rule isolation, and the loud failure on a missing pack.

`tests/test_mvp_layer.py` covers full-domain dispatch without a router, cross-cutting knowledge
reaching the cockpit prompt, a missing envelope blocking the whole chain, the platform-node rollup
shape, and fail-closed behaviour on incomplete state.

`tests/test_layer_handoff.py` covers the derived dependency map against the car-domain chain, wave
ordering, projection of an uncalled upstream, duplicate-call collapsing, the prose-free handoff
payload, rejection of a fabricated `upstream:` reference, rejection of another domain's subject, and
that a domain's own claims are not mistaken for cross-domain ones.
