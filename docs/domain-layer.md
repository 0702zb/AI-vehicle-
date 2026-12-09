# Layer Agent: five design domains plus the E/E foundation, one standard

This repository has exactly one domain standard: five design-domain tool agents
(`body`, `powertrain`, `cabin`, `chassis`, `adas`) plus the `ee` cross-domain
foundation tool in `src/concept_platform/layer_agents.py`, and the rule catalog in
`docs/agent-knowledge/conflict_rules.yaml`.

| Domain tool | Responsibility |
| --- | --- |
| `body` | Body structure, closures, exterior and aerodynamics |
| `powertrain` | E-motor, transmission, battery, HV architecture, charging and thermal management |
| `cabin` | Occupant package, HMI and cabin comfort |
| `chassis` | Suspension, steering, braking and vehicle dynamics |
| `adas` | Automated-driving functions, sensors and redundancy |
| `ee` | Cross-domain foundation: E/E architecture, network and software; not one of the five design domains |

The eight engineering knowledge packs under `docs/agent-knowledge` remain the
source material; their ownership is folded into the merged domains
(`04-propulsion`, `05-energy-charging` and `07-thermal` -> `powertrain`;
`02-cabin-ux` -> `cabin`; `06-ee-software` -> `ee`). `00-conflict-protocol` is
shared by every tool.

`engineering_knowledge.DOMAIN_PACKS`, `domain_knowledge.DOMAIN_DETAILS`,
`PROPERTY_RUBRICS`, the conflict rules, the prompt tests and the smoke test all use
this same word list. No second domain taxonomy is maintained in parallel.

## Workflow

```
orchestrator
  -> layer_agent
       Layer Router (once)
       -> dependency waves: body+ee -> cabin -> powertrain -> chassis -> adas
          (wave-internal concurrency; downstream tools receive upstream_handoffs)
       -> LayerAssessment(status, property_impacts, claims)
  -> conflict_check
       claims + conflict_rules.yaml -> PASS | REGENERATE | OPEN_CONFLICT
  -> property_agent -> reality_check -> user_review -> expert_review -> paper
```

- `plan_tool_waves` orders requested tools by `HANDOFF_DEPS`; a duplicated tool
  call is ignored (recorded as `duplicate_tool_calls`) and an unknown tool stays
  in the first wave and fails as `unknown_tool`. An upstream the router did not
  select is projected away, so a consumer never deadlocks on a domain that will
  not run this round.
- `build_handoff` reduces an upstream report to a status plus up to 24 claims
  (truncation is reported) and its property impacts. The prose `summary` is never
  handed over: it invites consumers to quote a sentence as a measured value.
- A consumer may cite a handed-over fact only as `upstream:<upstream subject>`
  with the identical value. The backend rejects fabricated citations, rewritten
  numbers and direct foreign-domain subjects, and the tool result becomes
  `BLOCKED` with `reason = handoff_contract_violation`.
- Only one hop is citable: claims that already carry the `upstream:` prefix are
  not re-exported, so `upstream:upstream:...` is impossible.
- A failed upstream still hands over a status-only entry, so its consumers must
  answer `blocked`/`unknown` instead of seeing nothing.
- The handoff ledger is frozen in `coverage.layer_handoff_ledger`; during a
  targeted regeneration, domains that did not re-run are taken from the frozen
  ledger (`frozen_handoffs`) instead of being re-executed.

- `REGENERATE` returns directly to `layer_agent`. The Router is not called again;
  only the domains named by `conflict_targets` run.
- Each regenerated tool receives `conflict_feedback` (rule id, severity, subject,
  required relation, current claim values, per-domain directive) and its
  `previous_claims`. It must revise the disputed claim or state why it is kept.
- `layer_agent` merges the new tool results into the previous round instead of
  replacing them. Claims from domains that did not need regeneration stay
  visible to the conflict checker and the Property Agent.
- If a targeted domain fails, its stale assessment is removed, so the rule that
  depended on it becomes `UNKNOWN` rather than silently passing on old data.
- Rounds are bounded by `MAX_REGENERATION_ROUNDS = 3`; a still-failing rule set
  becomes `OPEN_CONFLICT` and goes to human review.
- `conflict_check` reports `UNKNOWN` inputs separately. `PASS` means no rule
  violation was detected, not that every rule had complete evidence.

## Contracts

- A tool proposal is a `LayerAssessment`. `claims` are checkable statements with
  `subject = <domain>.<snake_case_key>`, value, unit, baseline and evidence class.
  Merged `powertrain` claims keep subsystem prefixes:
  `powertrain.drive_*`, `powertrain.energy_*`, `powertrain.thermal_*`.
- The conflict engine is a typed AST interpreter with an allowlisted function set;
  it never executes YAML text as Python.
- Each domain tool's system prompt embeds a rule-input contract derived from the
  titled core rules (`core_rule_inputs_by_domain`): exact subject names, unit or
  boolean type, and single numeric values. Ranges, `null` and prose are not
  checkable evidence; `null` claim values are dropped before evaluation, so the
  rule stays `UNKNOWN` with its missing inputs.
- `PASS` with zero verified rules is shown as "未校核（无有效输入）" in the UI;
  `PASS` only means no rule violation was detected, never that evidence was
  complete.
- Model proposals use `ProposalStatus` (`supported`, `assumption`, `unknown`,
  `blocked`). `PASS`/`FAIL` belong to deterministic checks, not model output.
- `conflict_check` writes: `conflict_report_ref`, `conflict_decision`,
  `conflict_round`, `conflict_targets`, `conflict_feedback`, `conflict_summary`
  and `conflict_next_actions`.

## Entry points

- `graph.py`: platform graph, including the front stage, the layer/conflict loop,
  property/reality checks and the review gates.
- `concept_orchestrator.py`: multi-concept fan-out; each concept runs the same
  layer -> conflict -> property -> reality chain.
- `web_demo.py`: local UI for the multi-concept orchestrator.
- `demo_property_flow.py` / `studio_demo.py`: developer/user demo using the same
  layer node and provider-neutral executor.

## Cost at the human gate

Cost is a projection, not a check. `presentation.build_cost_view` restates what each
domain submitted and never computes, converts or judges a number; `web_demo.py` exposes
the result as `cost` in the state payload and the UI renders one row per domain that ran.

Four gap classes are kept apart, because folding them together would turn "nobody
measured cost" into "cost is zero":

- the domain never ran (`domain_status` blocked or fail, so it could not have produced one);
- a record was submitted without an amount (`delta_value` null);
- an amount was submitted without a basis or unit;
- an amount was submitted in a currency other than CNY.

Only `per_vehicle` + `CNY` amounts enter the partial total. A one-off mould cost is shown
with `/一次性` and never added to a per-vehicle figure; a foreign-currency amount is shown
and excluded rather than converted at a rate nobody recorded. `partial_total_basis` is
absent when no domain produced an addable amount, so the UI states that no total exists
instead of printing `+0`.

The cost property id is now one constant, `engineering_knowledge.PROPERTY_COST_MEK`: the
rubric key, the prompt whitelist sentence and the projection filter all derive from it.
The whitelist sentence is generated by `layer_agents.domain_tool_system_instruction()`,
so it renders byte-identically while no longer being a second source of truth.

`DOMAIN_SUBMITTABLE_PROPERTY_IDS` is `tuple(PROPERTY_RUBRICS)` on this runtime. That looks
like it removes a guard, and it does: the earlier version named four submittable ids and
treated the other four rubrics as platform-level findings a domain may not hand over. This
runtime has one flat set of eight domain tools whose prompt whitelist lists all eight, so
keeping the narrower tuple would reject ids the prompt itself demands and block every
domain that obeyed its instructions. The check degrades to "must be a registered rubric",
which still catches a model inventing an id such as `bom_cost`.
`tests/test_property_ids.py` pins the relations that prose assertions cannot see, including
that the projection filter names a registered rubric and that the generated whitelist
contains no stray literal.

`docs/cost-evidence-contract.md` is the field contract for whoever assembles
`approved_package`: shape, gap semantics, and the rule that cost must not enter the
version-bundle hash while the cost-library version does enter `model_rule_versions`.

The `cost_mek` rubric no longer promises a verdict it cannot reach. Its `decision_rules`
used PASS / CONDITIONAL / FAIL while `ProposalStatus` deliberately excludes PASS and FAIL,
and its `required_evidence` asked for a "Program MEK target" that no schema carries;
`RULE-VEH-804`, the threshold it referred to, exists only in documentation. Nothing raised
because `render_property_rubric()` has no caller, so the rules never reached a model. The
rubric now states the four reachable statuses and lists the handovers a domain can
actually make; the pass/fail decision waits for RULE-VEH-804 and a place to inject the
target.

## Tests

`tests/test_workflow_smoke.py` covers the full description -> idea -> layer ->
conflict -> property flow, including one targeted regeneration. `tests/test_rule_checks.py`
covers the YAML engine, conflict reports and on-demand property/rule checks.
`tests/test_layer_prompts.py` guards the prompt contract for all six tools, and
`tests/test_layer_handoffs.py` guards the wave scheduler, handoff validation
(fabricated, rewritten and foreign-domain references, one-hop relay, status-only
handoffs) and the submittable-property-id check.

That last check is a backend rule, not a prompt request: the domain instruction lists
the ids a domain may declare, but nothing enforced the list, so a model answering
`bom_cost` instead of `cost_mek` produced a structurally valid proposal whose cost row
the projection dropped. Rejecting the id costs the whole domain its result — downstream
domains see `status=blocked` and degrade — because quietly dropping the record would
leave a report that reads as complete with a fact missing from it. The check runs on the
first pass and again after a key-metric contract repair, since a repair regenerates the
whole proposal and can reintroduce an id the first pass did not carry.
