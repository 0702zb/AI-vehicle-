"""The layer agent follows the handoff contract instead of forbidding cross-domain use."""

from __future__ import annotations

from typing import Any

import pytest

from concept_platform.agents import ProviderRequest, ProviderResponse
from concept_platform.domains.dependencies import DOMAIN_DEPENDENCIES, DomainId
from concept_platform.engineering_knowledge import DOMAIN_SUBMITTABLE_PROPERTY_IDS
from concept_platform.layer_agents import (
    HANDOFF_DEPS,
    SHARED_RULES,
    TOOL_DOMAINS,
    create_layer_agent_node,
    plan_tool_waves,
)
from concept_platform.state import NodeStatus

PROJECT = "project-h"
CONCEPT = "concept-h"
VERSION = "brief-v1"
MANIFEST = "sha256:handoff"


def assessment(
    domain: str,
    claims: tuple[tuple[str, Any], ...] = (),
    property_ids: tuple[str, ...] = ("mass",),
) -> dict[str, Any]:
    return {
        "project_id": PROJECT,
        "concept_id": CONCEPT,
        "concept_version": VERSION,
        "context_manifest_hash": MANIFEST,
        "status": "supported",
        "summary": f"{domain} 架构报告正文，这一段不应被交接给下游。",
        "layer_id": domain,
        "property_impacts": [
            {
                "property_id": property_id,
                "description": f"{domain} hands off one {property_id} impact.",
                "engineering_implications": "Needs deterministic verification.",
                "evidence_class": "ASSUMED",
                "source_ids": [],
                "confidence": "LOW",
            }
            for property_id in property_ids
        ],
        "claims": [
            {
                "subject": subject,
                "value": value,
                "unit": "mm",
                "baseline": "GVW",
                "evidence_class": "ASSUMED",
                "confidence": "LOW",
                "statement": f"{subject} is stated by {domain}.",
            }
            for subject, value in claims
        ],
        "overall_assessment": "FEASIBLE_WITH_CONDITIONS",
    }


def router_output(tool_names: tuple[str, ...]) -> dict[str, Any]:
    return {
        "project_id": PROJECT,
        "concept_id": CONCEPT,
        "concept_version": VERSION,
        "context_manifest_hash": MANIFEST,
        "status": "supported",
        "summary": "route",
        "evidence_refs": [],
        "reasoning": "概念线索决定调用这些域。",
        "tool_calls": [
            {"tool_name": name, "arguments": {"focus": f"{name} 架构关注点"}}
            for name in tool_names
        ],
    }


class ScriptedAdapter:
    """Provider that records the call order and the exact task input of each domain."""

    def __init__(self, router: dict[str, Any], domains: dict[str, dict[str, Any]]) -> None:
        self.router = router
        self.domains = domains
        self.order: list[str] = []
        self.inputs: dict[str, dict[str, Any]] = {}

    async def complete(self, request: ProviderRequest) -> ProviderResponse:
        if request.agent_id == "layer_router":
            self.order.append("router")
            return ProviderResponse(structured_output=self.router, model_version="mock-v1")
        name = request.agent_id.removeprefix("tool_")
        self.order.append(name)
        self.inputs[name] = dict(request.task_input)
        return ProviderResponse(structured_output=self.domains[name], model_version="mock-v1")


def initial_state(**coverage: Any) -> dict[str, Any]:
    return {
        "run_id": "run-handoff",
        "brief_version": VERSION,
        "context_manifest_hash": MANIFEST,
        "node_status": {},
        "coverage": {
            "project_id": PROJECT,
            "concept_id": CONCEPT,
            "selected_concept": "概念：轻量城市通勤舱。",
            **coverage,
        },
        "result_ids": [],
        "approval_version": None,
        "pending_writes": [],
    }


async def run_node(
    tool_names: tuple[str, ...],
    domains: dict[str, dict[str, Any]],
    **coverage: Any,
) -> tuple[dict[str, Any], ScriptedAdapter]:
    adapter = ScriptedAdapter(router_output(tool_names), domains)
    node = create_layer_agent_node(adapter=adapter, model_version="mock-v1")
    return await node(initial_state(**coverage)), adapter


def test_handoff_chain_matches_the_five_domain_dependencies() -> None:
    assert TOOL_DOMAINS["interior"] is DomainId.COCKPIT
    assert TOOL_DOMAINS["drive"] is DomainId.POWERTRAIN
    assert TOOL_DOMAINS["energy"] is DomainId.POWERTRAIN

    assert HANDOFF_DEPS["body"] == ()
    assert HANDOFF_DEPS["interior"] == ("body",)
    assert HANDOFF_DEPS["drive"] == ("body", "interior")
    assert HANDOFF_DEPS["energy"] == ("body", "interior")
    assert set(HANDOFF_DEPS["chassis"]) == {"body", "energy", "drive"}
    assert set(HANDOFF_DEPS["adas"]) == {"chassis", "interior"}
    assert HANDOFF_DEPS["ee"] == ()
    assert HANDOFF_DEPS["thermal"] == ()


def test_every_handoff_dependency_is_a_real_domain_edge() -> None:
    """The tool-level map may only encode edges the car-domain chain already has."""

    for name, upstreams in HANDOFF_DEPS.items():
        domain = TOOL_DOMAINS.get(name)
        if domain is None:
            assert upstreams == ()
            continue
        for upstream in upstreams:
            upstream_domain = TOOL_DOMAINS[upstream]
            assert upstream_domain in DOMAIN_DEPENDENCIES[domain]


def test_waves_place_every_upstream_before_its_consumer() -> None:
    waves = plan_tool_waves(("adas", "chassis", "interior", "drive", "body"))
    position = {name: index for index, wave in enumerate(waves) for name in wave}

    assert position["body"] < position["interior"] < position["drive"]
    assert position["drive"] < position["chassis"] < position["adas"]

    for consumer, upstreams in HANDOFF_DEPS.items():
        if consumer not in position:
            continue
        for upstream in upstreams:
            if upstream in position:
                assert position[upstream] < position[consumer]


def test_root_domains_share_the_first_wave() -> None:
    assert plan_tool_waves(("body", "ee", "thermal")) == (("body", "ee", "thermal"),)


def test_an_upstream_that_is_not_called_is_projected_away() -> None:
    """Regeneration re-runs a subset; a missing upstream must not deadlock the wave."""

    assert plan_tool_waves(("chassis",)) == (("chassis",),)
    assert plan_tool_waves(("chassis", "body")) == (("body",), ("chassis",))


def test_duplicate_requests_are_planned_once() -> None:
    assert plan_tool_waves(("body", "body")) == (("body",),)


def test_a_cycle_is_rejected_instead_of_looping(monkeypatch: pytest.MonkeyPatch) -> None:
    from concept_platform import layer_agents

    monkeypatch.setattr(
        layer_agents,
        "HANDOFF_DEPS",
        {"body": ("chassis",), "chassis": ("body",)},
    )

    with pytest.raises(ValueError, match="cycle"):
        layer_agents.plan_tool_waves(("body", "chassis"))


@pytest.mark.asyncio
async def test_consumer_receives_structured_handoff_not_prose() -> None:
    domains = {
        "body": assessment("body", (("body.wheelbase_mm", 2900),)),
        "chassis": assessment("chassis", (("upstream:body.wheelbase_mm", 2900),)),
    }
    result, adapter = await run_node(("body", "chassis"), domains)

    assert adapter.order == ["router", "body", "chassis"]
    assert adapter.inputs["body"]["upstream_handoffs"] == []

    handoff = adapter.inputs["chassis"]["upstream_handoffs"][0]
    assert handoff["from_domain"] == "body"
    assert handoff["claims"][0]["subject"] == "body.wheelbase_mm"
    assert "summary" not in handoff
    assert result["node_status"]["layer_agent"] is NodeStatus.SUPPORTED
    assert result["coverage"]["layer_agent_trace"]["handoff_waves"] == [["body"], ["chassis"]]


@pytest.mark.asyncio
async def test_citing_an_upstream_that_was_not_handed_over_blocks_the_domain() -> None:
    domains = {
        "body": assessment("body", (("body.wheelbase_mm", 2900),)),
        "chassis": assessment("chassis", (("upstream:interior.h30_mm", 300),)),
    }
    result, _ = await run_node(("body", "chassis"), domains)

    assert result["node_status"]["layer_agent"] is NodeStatus.BLOCKED
    trace = result["coverage"]["layer_agent_trace"]["tool_results"]["chassis"]
    assert trace["error"] == "AgentBackendValidationError"
    assert "upstream:interior.h30_mm" in trace["reason"]


@pytest.mark.asyncio
async def test_a_property_id_outside_the_whitelist_blocks_the_domain() -> None:
    """A model that answers `bom_cost` instead of `cost_mek` must not look successful.

    Before this check the proposal was structurally valid, the cost row was silently
    dropped by the projection and the approval screen reported "no domain submitted
    cost this run" — with every test green.
    """

    domains = {"body": assessment("body", property_ids=("mass", "bom_cost"))}
    result, _ = await run_node(("body",), domains)

    assert result["node_status"]["layer_agent"] is NodeStatus.BLOCKED
    trace = result["coverage"]["layer_agent_trace"]["tool_results"]["body"]
    assert trace["error"] == "AgentBackendValidationError"
    assert "bom_cost" in trace["reason"]
    assert "cost_mek" in trace["reason"]  # the allowed set is quoted back


@pytest.mark.asyncio
async def test_a_registered_rubric_the_domain_does_not_own_is_still_rejected() -> None:
    """`investment` has a rubric, but it is a platform-level finding, not a handover."""

    domains = {"body": assessment("body", property_ids=("investment",))}
    result, _ = await run_node(("body",), domains)

    assert result["node_status"]["layer_agent"] is NodeStatus.BLOCKED
    trace = result["coverage"]["layer_agent_trace"]["tool_results"]["body"]
    assert "investment" in trace["reason"]


@pytest.mark.asyncio
async def test_the_allowed_property_ids_are_accepted() -> None:
    """No false rejection: the full whitelist passes in one proposal."""

    domains = {"body": assessment("body", property_ids=DOMAIN_SUBMITTABLE_PROPERTY_IDS)}
    result, _ = await run_node(("body",), domains)

    assert result["node_status"]["layer_agent"] is NodeStatus.SUPPORTED
    impacts = result["coverage"]["layer_agent_trace"]["tool_results"]["body"]["assessment"][
        "property_impacts"
    ]
    assert {impact["property_id"] for impact in impacts} == set(DOMAIN_SUBMITTABLE_PROPERTY_IDS)


@pytest.mark.asyncio
async def test_the_rejection_message_quotes_the_shared_tuple() -> None:
    """The allowed set in the message is derived, so it cannot drift from the rubric."""

    domains = {"body": assessment("body", property_ids=("bom_cost",))}
    result, _ = await run_node(("body",), domains)

    reason = result["coverage"]["layer_agent_trace"]["tool_results"]["body"]["reason"]
    assert "allowed: " + ", ".join(DOMAIN_SUBMITTABLE_PROPERTY_IDS) in reason


@pytest.mark.asyncio
async def test_claiming_another_domains_fact_blocks_the_domain() -> None:
    """Copying the number without the handoff reference still steals the authority."""

    domains = {
        "body": assessment("body", (("body.wheelbase_mm", 2900),)),
        "chassis": assessment("chassis", (("body.wheelbase_mm", 2900),)),
    }
    result, _ = await run_node(("body", "chassis"), domains)

    assert result["node_status"]["layer_agent"] is NodeStatus.BLOCKED
    trace = result["coverage"]["layer_agent_trace"]["tool_results"]["chassis"]
    assert "another domain" in trace["reason"]


@pytest.mark.asyncio
async def test_own_claims_are_not_mistaken_for_cross_domain_ones() -> None:
    domains = {
        "body": assessment("body", (("body.wheelbase_mm", 2900), ("body.cd", 0.26))),
        "chassis": assessment("chassis", (("chassis.track_mm", 1580),)),
    }
    result, _ = await run_node(("body", "chassis"), domains)

    assert result["node_status"]["layer_agent"] is NodeStatus.SUPPORTED


@pytest.mark.asyncio
async def test_a_blocked_upstream_hands_over_its_status_not_a_guess() -> None:
    blocked = assessment("body")
    blocked["property_impacts"] = []
    domains = {"chassis": assessment("chassis")}

    adapter = ScriptedAdapter(
        router_output(("body", "chassis")), {"body": blocked, "chassis": domains["chassis"]}
    )
    node = create_layer_agent_node(adapter=adapter, model_version="mock-v1")
    result = await node(initial_state())

    # An empty property_impacts tuple fails schema validation, so body must be blocked.
    # Its status still reaches the consumer: without it the rule "a blocked upstream
    # forces blocked/unknown downstream" could never fire, because the consumer would
    # see no entry at all and could not tell "blocked" from "never called".
    assert result["coverage"]["layer_agent_trace"]["tool_results"]["body"]["status"] == "blocked"
    handoff = adapter.inputs["chassis"]["upstream_handoffs"]
    assert [item["from_domain"] for item in handoff] == ["body"]
    assert handoff[0]["status"] == "blocked"
    assert handoff[0]["claims"] == []


@pytest.mark.asyncio
async def test_restating_a_handed_over_value_with_a_different_number_is_rejected() -> None:
    """The citation key alone must not license a rewrite of the owner's fact."""

    domains = {
        "body": assessment("body", (("body.wheelbase_mm", 2900),)),
        "chassis": assessment("chassis", (("upstream:body.wheelbase_mm", 3200),)),
    }
    result, _ = await run_node(("body", "chassis"), domains)

    assert result["node_status"]["layer_agent"] is NodeStatus.BLOCKED
    trace = result["coverage"]["layer_agent_trace"]["tool_results"]["chassis"]
    assert "different number" in trace["reason"]


@pytest.mark.asyncio
async def test_a_handed_over_value_may_be_restated_with_an_equal_number() -> None:
    """2900 and 2900.0 are the same claim; a float round-trip must not block."""

    domains = {
        "body": assessment("body", (("body.wheelbase_mm", 2900),)),
        "chassis": assessment("chassis", (("upstream:body.wheelbase_mm", 2900.0),)),
    }
    result, _ = await run_node(("body", "chassis"), domains)

    assert result["node_status"]["layer_agent"] is NodeStatus.SUPPORTED


@pytest.mark.asyncio
async def test_a_relayed_value_cannot_be_relayed_again() -> None:
    """Re-keying an already prefixed subject would launder a value one hop further."""

    domains = {
        "body": assessment("body", (("body.wheelbase_mm", 2900),)),
        "interior": assessment("interior", (("upstream:body.wheelbase_mm", 2900),)),
        "drive": assessment("drive", (("upstream:upstream:body.wheelbase_mm", 2900),)),
    }
    result, adapter = await run_node(("body", "interior", "drive"), domains)

    assert result["node_status"]["layer_agent"] is NodeStatus.BLOCKED
    trace = result["coverage"]["layer_agent_trace"]["tool_results"]["drive"]
    assert "absent from this round" in trace["reason"]
    # The relay stays visible to the consumer for audit, it just is not re-citable.
    relayed = [
        item
        for item in adapter.inputs["drive"]["upstream_handoffs"]
        if item["from_domain"] == "interior"
    ]
    assert relayed[0]["claims"][0]["subject"] == "upstream:body.wheelbase_mm"


@pytest.mark.asyncio
async def test_a_truncated_handoff_is_reported_instead_of_looking_fabricated() -> None:
    body_claims = tuple((f"body.metric_{index}", index) for index in range(24)) + (
        ("body.wheelbase_mm", 2900),
    )
    domains = {
        "body": assessment("body", body_claims),
        "chassis": assessment("chassis", (("upstream:body.wheelbase_mm", 2900),)),
    }
    result, _ = await run_node(("body", "chassis"), domains)

    assert result["node_status"]["layer_agent"] is NodeStatus.BLOCKED
    trace = result["coverage"]["layer_agent_trace"]
    assert trace["truncated_handoffs"] == ["body"]


@pytest.mark.asyncio
async def test_regeneration_reuses_the_frozen_ledger_instead_of_blocking() -> None:
    """Round 2 re-runs only the conflicting domain; its upstream facts are frozen."""

    handoffs = {
        "body": {
            "from_domain": "body",
            "layer_id": "body",
            "status": "supported",
            "claims": [
                {
                    "subject": "body.wheelbase_mm",
                    "value": 2900,
                    "unit": "mm",
                    "baseline": "GVW",
                    "evidence_class": "ASSUMED",
                    "confidence": "LOW",
                }
            ],
            "claims_truncated": 0,
            "property_impacts": [],
        }
    }
    domains = {
        "chassis": assessment("chassis", (("upstream:body.wheelbase_mm", 2900),)),
    }
    result, adapter = await run_node(
        ("body", "chassis"),
        domains,
        conflict_targets=["chassis"],
        layer_handoff_ledger=handoffs,
    )

    assert adapter.order == ["router", "chassis"]
    frozen = adapter.inputs["chassis"]["upstream_handoffs"]
    assert [item["from_domain"] for item in frozen] == ["body"]
    assert result["node_status"]["layer_agent"] is NodeStatus.SUPPORTED
    assert result["coverage"]["layer_agent_trace"]["frozen_handoffs"] == ["body"]


@pytest.mark.asyncio
async def test_a_fresh_result_in_the_same_round_wins_over_the_ledger() -> None:
    stale = {
        "body": {
            "from_domain": "body",
            "layer_id": "body",
            "status": "supported",
            "claims": [
                {
                    "subject": "body.wheelbase_mm",
                    "value": 2800,
                    "unit": "mm",
                    "baseline": "GVW",
                    "evidence_class": "ASSUMED",
                    "confidence": "LOW",
                }
            ],
            "claims_truncated": 0,
            "property_impacts": [],
        }
    }
    domains = {
        "body": assessment("body", (("body.wheelbase_mm", 2900),)),
        "chassis": assessment("chassis", (("upstream:body.wheelbase_mm", 2900),)),
    }
    result, adapter = await run_node(("body", "chassis"), domains, layer_handoff_ledger=stale)

    assert result["node_status"]["layer_agent"] is NodeStatus.SUPPORTED
    assert adapter.inputs["chassis"]["upstream_handoffs"][0]["claims"][0]["value"] == 2900


def test_the_rule_states_one_hop_and_verbatim_restatement() -> None:
    assert "一跳" in SHARED_RULES
    assert "原值转述" in SHARED_RULES


@pytest.mark.asyncio
async def test_duplicate_tool_calls_run_once() -> None:
    domains = {"body": assessment("body", (("body.wheelbase_mm", 2900),))}
    result, adapter = await run_node(("body", "body"), domains)

    assert adapter.order == ["router", "body"]
    assert result["coverage"]["layer_agent_trace"]["duplicate_tool_calls"] == ["body"]


def test_the_rule_no_longer_forbids_every_cross_domain_reference() -> None:
    assert "upstream:<上游原 subject>" in SHARED_RULES
    assert "不得引用、比较或推断其它领域" not in SHARED_RULES
    assert "blocked 或 unknown" in SHARED_RULES
