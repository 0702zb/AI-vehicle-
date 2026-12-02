"""The layer agent follows the handoff contract instead of forbidding cross-domain use."""

from __future__ import annotations

from typing import Any

import pytest

from concept_platform.agents import ProviderRequest, ProviderResponse
from concept_platform.domains.dependencies import DOMAIN_DEPENDENCIES, DomainId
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


def assessment(domain: str, claims: tuple[tuple[str, Any], ...] = ()) -> dict[str, Any]:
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
                "property_id": "mass",
                "description": f"{domain} hands off one mass impact.",
                "engineering_implications": "Needs deterministic verification.",
                "evidence_class": "ASSUMED",
                "source_ids": [],
                "confidence": "LOW",
            }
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

    # An empty property_impacts tuple fails schema validation, so body must be blocked
    # and chassis must still run without receiving a fabricated handoff.
    assert result["coverage"]["layer_agent_trace"]["tool_results"]["body"]["status"] == "blocked"
    assert adapter.inputs["chassis"]["upstream_handoffs"] == []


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
