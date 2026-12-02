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

### What the subgraph does report (facts, not a handoff)

`DomainProposal` now carries typed `property_impacts`, the domain node writes them into
`domain_assessments`, and `DomainLayerResult.as_payload()` hands them out under `assessments`.
Before this the subgraph reported a status and a free-form `handoff` but no comparable fact, so a
consumer that switched the runtime saw every domain as "not provided" — the projection could not
tell "no domain measured cost" from "this runtime has nowhere to put a number".

Facts are not a handoff. They are not comparable across domains, they are not re-cited by a
downstream domain, and nothing checks their provenance. The gap above still stands.

## Single source for property ids (已实施)

### 现状：`cost_mek` 曾有六处独立定义

| 位置 | 形态 | 作用 |
| --- | --- | --- |
| `engineering_knowledge.PROPERTY_RUBRICS` 的键 | 字典键 | rubric 表的权威 |
| 同一 rubric 的 `property_id=` 参数 | 与上一行重复，改动需同步两处 | rubric 自述 |
| `layer_agents` 域 Agent 的 `system_instruction` | 提示词字符串白名单 | 告诉模型可以声明哪些属性 |
| `prompts.LAYER_REQUIRED_OUTPUT_RULE` | 英文成本段 | 说明增量字段怎么填 |
| `layer_agents.SHARED_RULES` | 中文成本段 | 同上，中文一套 |
| `domains.prompts.POLICY_TEMPLATE` | 域子图的成本段 | 同上，第三套 |
| `presentation._COST_PROPERTY_ID` | 成本投影的筛选项 | 决定审批台显示哪些行 |

**失效方式不是报错，是静默。** 任何一处改名，其余几处依然工作：成本表变成每域"未提供"，
rubric 依然被注册，提示词依然允许旧 id。界面上表现为"这一轮没有域提成本"，而没有任何断言失败。
这和 C-25 修掉的那类缺陷同源——把同一事实的字符串副本分散在多个模块，靠人工同步维持一致。

三处 prose（`prompts.py` / `SHARED_RULES` / `POLICY_TEMPLATE`）已被 `tests/test_layer_prompts.py`
锁住存在性，但锁的是子串：`assert "cost_mek" in rule` 在把 id 改成 `cost_mek_cny` 后仍然通过。
真正裸奔的是 `presentation._COST_PROPERTY_ID`——改名后提示词测试全绿，只有成本投影变黑。

### 约束

`engineering_knowledge.py` 只依赖 stdlib 与 `pydantic`，不 import 任何 `concept_platform`
模块。因此任何模块都可以安全 import 它，不会形成环：`presentation → engineering_knowledge`
是单向的。这一点决定了下面的方案取舍。

### 三个候选

**方案 A：常量放 `engineering_knowledge`，其余引用（推荐）**

```python
# engineering_knowledge.py 顶部
PROPERTY_COST_MEK = "cost_mek"
#: Property ids a domain agent may declare. Narrower than PROPERTY_RUBRICS on purpose:
#: investment / cop / durability are platform-level findings, not domain deliverables.
DOMAIN_SUBMITTABLE_PROPERTY_IDS: tuple[str, ...] = (
    "mass",
    "package_space",
    "efficiency_range",
    PROPERTY_COST_MEK,
)

PROPERTY_RUBRICS: Mapping[str, PropertyRubric] = {
    ...
    PROPERTY_COST_MEK: PropertyRubric(property_id=PROPERTY_COST_MEK, ...),
}
```

```python
# layer_agents.py
from concept_platform.engineering_knowledge import DOMAIN_SUBMITTABLE_PROPERTY_IDS

+ "property_impacts.property_id 只能使用 "
+ "、".join(DOMAIN_SUBMITTABLE_PROPERTY_IDS)
+ "。"

# presentation.py
from concept_platform.engineering_knowledge import PROPERTY_COST_MEK
_COST_PROPERTY_ID = PROPERTY_COST_MEK
```

理由：rubric 表已经是事实权威，`DOMAIN_SUBMITTABLE_PROPERTY_IDS` 只是把"允许提交的**子集**"
写在权威旁边。提示词白名单从常量派生后，新增属性只改一处。

**方案 B：新建 `property_ids.py` 只放常量**

零语义绑定、零依赖，但也意味着"哪些 id 有 rubric"与"哪些 id 允许提交"分居两个文件，改名时仍需
同时改两处。它解决的是重复字符串，不解决**两套事实分家**。除非将来 property id 被多个独立包
共用，否则不如 A。

**方案 C：只加一条测试，不改代码**

```python
def test_every_submittable_property_id_has_a_rubric() -> None:
    assert set(DOMAIN_SUBMITTABLE_PROPERTY_IDS) <= set(PROPERTY_RUBRICS)
```

成本最低，能防住"提示词允许了一个没有 rubric 的 id"，但防不住"投影常量与 rubric 键不一致"
（投影常量在 `presentation`，测试无法从提示词侧推出它）。可作为 A 的补充，不能替代 A。

### 推荐落地顺序

1. `engineering_knowledge.py` 加 `PROPERTY_COST_MEK` 与 `DOMAIN_SUBMITTABLE_PROPERTY_IDS`；
   `PROPERTY_RUBRICS` 的键改用常量。
2. `layer_agents.py` 与 `domains/prompts.py` 的白名单改为 `"、".join(...)`；
   `presentation.py` 引用常量。
3. 加方案 C 的两条测试（子集关系 + 投影常量等于 rubric 键）。
4. 可选强化：`run_tool` 在解析 proposal 后校验 `property_id ∈ DOMAIN_SUBMITTABLE_PROPERTY_IDS`，
   把提示词约束变成后端约束。这一步会新增一条拒绝路径，需要同步 `docs/agent-knowledge/` 的说明，
   建议单独一笔提交。

影响面：4 个文件、约 20 行、无行为变更（提示词文本内容等价）。风险点是 `PROPERTY_RUBRICS`
的键从字面量变成变量后，若有测试按字符串字面量断言字典键，需要一起改——`grep "cost_mek"` 可见
范围可控。

### 实施结果

按方案 A + 方案 C 落地，提示词文本逐字不变（改后 `domain_tool_system_instruction("body")`
仍包含原文白名单句）。

| 改动 | 文件 |
| --- | --- |
| 新增 `PROPERTY_COST_MEK`、`DOMAIN_SUBMITTABLE_PROPERTY_IDS`；rubric 键与参数改用常量 | `engineering_knowledge.py` |
| 抽出 `domain_tool_system_instruction()`，白名单由 `"、".join(DOMAIN_SUBMITTABLE_PROPERTY_IDS)` 生成 | `layer_agents.py` |
| `_COST_PROPERTY_ID` 改为引用常量 | `presentation.py` |
| 四条一致性测试（子集、键等于 `property_id`、投影指向已注册 rubric、白名单由元组生成） | `tests/test_property_ids.py` |

第四条测试是文档原先认为做不到的那一条：投影常量虽然住在 `presentation`，测试可以直接 import
它做断言，不需要从提示词侧反推。因此"投影与 rubric 不一致"现在也会失败。

未做：无。第 4 步（后端校验）已在下一笔实现，见 C-28。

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
| C-23 | The cost increment is an optional typed amount on `PropertyImpact` (`delta_value` / `delta_unit` / `delta_basis`). The projection normalises basis spellings, sums only per-vehicle amounts that share one non-empty unit, sums a domain's own same-basis parts and flags a mixed set, and reports an absent or unpriced domain as a gap, never as zero — an incomplete total must not read as a complete one at the approval gate |
| C-24 | The subgraph reports facts, not only statuses: `domain_assessments` → `DomainLayerResult.assessments`. The population of the cost table is every domain that ran (`domain_status`), so the deterministic body assembly shows up as a gap instead of vanishing from the table |
| C-25 | Cost is summed in one currency. `RMB` / `元` / `¥` / `人民币` normalise to `CNY`; any other code is displayed and excluded from the total rather than added without a rate. A blocked or failed domain is labelled "not run", which is different from "no record submitted" |
| C-26 | A property id that appears as a rubric key, a prompt whitelist entry and a projection filter is one fact with three copies. `PROPERTY_COST_MEK` and `DOMAIN_SUBMITTABLE_PROPERTY_IDS` now live next to the rubric table and the other sites derive from them; `tests/test_property_ids.py` pins the three relationships prose assertions cannot see (the existing `"cost_mek" in rule` check still passes after a rename to `cost_mek_cny`, because it is a substring test) |
| C-27 | The `cost_mek` rubric demanded a verdict the platform forbids and evidence it cannot receive: `decision_rules` spoke PASS/CONDITIONAL/FAIL while `ProposalStatus` deliberately excludes PASS and FAIL, `required_evidence` asked for a "Program MEK target" that no schema carries, and `RULE-VEH-804` exists only in documentation. Nothing raised because `render_property_rubric()` has no caller. The rubric now states four-state rules and lists the handovers a domain can actually make; the pass/fail decision waits for RULE-VEH-804 |
| C-28 | The property-id whitelist was a prompt request with no backend behind it: a domain answering `bom_cost` instead of `cost_mek` produced a valid proposal whose cost row the projection dropped, and the approval screen said "no domain submitted cost this run". `validate_submittable_property_ids` now rejects the whole proposal with `AgentBackendValidationError` and quotes the allowed set from `DOMAIN_SUBMITTABLE_PROPERTY_IDS`. It blocks the domain rather than dropping the record, because a silently removed fact leaves a report that reads as complete — the same reasoning as C-20 and C-22 |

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

`tests/test_cost_view.py` covers the priced / submitted-but-unpriced / absent trio, refusal to sum
across bases and currencies, rejection of string and boolean amounts, the trace fallback, the
summary and terminal projection, and that `extra="forbid"` still rejects a misspelled cost field.

`tests/test_property_ids.py` covers the three relationships that keep one property id from drifting
into three: the domain whitelist is a subset of the rubric table, every rubric is keyed by its own
`property_id`, the cost projection filter names a registered rubric, and the prompt whitelist is
generated from the shared tuple rather than written out again.

`tests/test_layer_handoff.py` covers the derived dependency map against the car-domain chain, wave
ordering, projection of an uncalled upstream, duplicate-call collapsing, the prose-free handoff
payload, rejection of a fabricated `upstream:` reference, rejection of another domain's subject,
that a domain's own claims are not mistaken for cross-domain ones, rejection of a rewritten value
under a valid key, numeric equality across `int`/`float`, rejection of a two-hop relay, the
status-only handoff of a blocked upstream, truncation visibility, and the frozen ledger a
regeneration round reads instead of blocking. It also covers the other boundary rejection:
a property id outside `DOMAIN_SUBMITTABLE_PROPERTY_IDS` blocks the domain, a rubric that
exists but is not a domain deliverable (e.g. `investment`) is still rejected, the full
whitelist is accepted without false rejection, and the error quotes the shared tuple.
