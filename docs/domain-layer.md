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
- **The backend enforces it.** `validate_handoff_refs` rejects three shapes: a subject this round
  never handed over; a handed-over subject restated with a different number; another domain's subject
  written directly even when the number matches. All fail closed as `BLOCKED` with the reason in the
  trace.
- **The citation is one hop, and the value is verbatim.** `handed_over_claims` skips claims whose
  subject already carries `upstream:`, so `upstream:upstream:...` cannot launder a value through an
  intermediate domain; the value comparison uses numeric equality, so `2900` and `2900.0` are the
  same claim while `3200` is a rewrite.
- **A failed upstream still hands over its status.** `build_status_handoff` puts a claim-free entry
  with `status=blocked` into the payload. Otherwise the consumer sees nothing at all and cannot
  distinguish "blocked" from "never called", which would make the shared rule ("a blocked upstream
  forces `blocked`/`unknown` downstream") impossible to obey.
- **Regeneration reads a frozen ledger.** Round 2 re-runs only the conflicting domains, so it cannot
  re-derive its upstream facts. The node writes `coverage["layer_handoff_ledger"]` and reads it back
  on the next entry; a domain re-run in the same round overrides its ledger entry. Without this every
  legitimate `upstream:` reference in round 2 would be rejected as fabrication — the opposite of §7.5
  (a frozen domain is realigned, never overwritten).
- **Truncation is visible.** `build_handoff` caps claims at `MAX_HANDOFF_CLAIMS = 24` and reports
  `claims_truncated`, surfaced in `layer_agent_trace.truncated_handoffs`. A citation of the 25th claim
  is still rejected, but the trace now explains why instead of leaving it looking fabricated.

Cost: a full eight-domain run is five waves instead of one, so wall-clock latency grows with chain
depth. The MVP scope (cockpit + powertrain) is two waves.

### What the subgraph does not do (known gap, not a violation)

The `domains/` subgraph enforces the handoff contract only in its weak form. `make_domain_node`
injects no `upstream_handoffs` and `DomainTaskInput` has no such field, so cockpit cannot receive a
body envelope value as a claim, and `DomainProposal.handoff` is checked for field presence
(`missing_handoff_fields`) but not for provenance. Consequences:

- the five-domain chain in the subgraph is an **execution order**, not a data handoff;
- a consumer cannot commit the `upstream:` violation because it has no citation channel at all, so
  the contract is not broken — it is unimplemented;
- the policy line "a field the upstream did not produce is `blocked`" stays unenforceable there for
  the same reason: the node never tells the model what the upstream produced.

Closing it requires reading the upstream proposal artifact inside the subgraph (a store read plus a
`DomainTaskInput` field) and deciding whether the subgraph or `layer_agents.py` is the single runtime;
until then only the legacy node is contract-complete.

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
| C-19 | The reference check compares the restated value, not just the `upstream:` key; a valid key with a rewritten number is a C1-class fact rewrite |
| C-20 | A relay is not a handover: `upstream:`-prefixed claims are not re-citable, so a value cannot be laundered through an intermediate domain |
| C-21 | Regeneration reuses `coverage["layer_handoff_ledger"]`; without it round 2 rejects every legitimate upstream reference as fabricated |
| C-22 | A blocked domain hands over `status=blocked` with no claims, so the "depend on a blocked upstream ⇒ blocked/unknown" rule is enforceable |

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
payload, rejection of a fabricated `upstream:` reference, rejection of another domain's subject,
that a domain's own claims are not mistaken for cross-domain ones, rejection of a rewritten value
under a valid key, numeric equality across `int`/`float`, rejection of a two-hop relay, the
status-only handoff of a blocked upstream, truncation visibility, and the frozen ledger a
regeneration round reads instead of blocking.
