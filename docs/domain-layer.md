# Layer Agent: eight domain tools, one standard

This repository has exactly one domain standard: the eight tool agents in
`src/concept_platform/layer_agents.py` plus the rule catalog in
`docs/agent-knowledge/conflict_rules.yaml`.

| Domain tool | Responsibility |
| --- | --- |
| `body` | Body structure, closures, exterior and aerodynamics |
| `chassis` | Suspension, steering, braking and vehicle dynamics |
| `energy` | Battery, HV architecture, charging and energy management |
| `interior` | Occupant package, HMI and cabin comfort |
| `drive` | E-motor, transmission and traction performance |
| `ee` | E/E architecture, network and software |
| `thermal` | Cooling circuits and thermal management |
| `adas` | Automated-driving functions, sensors and redundancy |

`engineering_knowledge.DOMAIN_PACKS`, `domain_knowledge.DOMAIN_DETAILS`,
`PROPERTY_RUBRICS`, the conflict rules, the prompt tests and the smoke test all use
this same word list. No second domain taxonomy is maintained in parallel.

## Workflow

```
orchestrator
  -> layer_agent
       Layer Router (once)
       -> concurrent body/chassis/... tool calls
       -> LayerAssessment(status, property_impacts, claims)
  -> conflict_check
       claims + conflict_rules.yaml -> PASS | REGENERATE | OPEN_CONFLICT
  -> property_agent -> reality_check -> user_review -> expert_review -> paper
```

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
- The conflict engine is a typed AST interpreter with an allowlisted function set;
  it never executes YAML text as Python.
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

## Tests

`tests/test_workflow_smoke.py` covers the full description -> idea -> layer ->
conflict -> property flow, including one targeted regeneration. `tests/test_rule_checks.py`
covers the YAML engine, conflict reports and on-demand property/rule checks.
`tests/test_layer_prompts.py` guards the prompt contract for all eight domains.
