"""End-to-end smoke test for description -> idea -> layer fan-out -> conflict rollback."""

from __future__ import annotations

from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from concept_platform.agents import (
    AgentDefinition,
    AgentExecutor,
    AgentRegistry,
    MockProvider,
    ProviderRegistry,
    ProviderResponse,
)
from concept_platform.artifacts import LocalArtifactStore
from concept_platform.concept_briefing import (
    DESCRIPTION_AGENT_ID,
    IDEA_AGENT_ID,
    ConceptDescription,
    DescriptionInput,
    DescriptionService,
    IdeaInput,
    IdeaProposal,
    IdeaService,
    RetrievedEvidence,
    make_description_confirmation_node,
    make_description_node,
    make_idea_node,
    make_idea_selection_node,
)
from concept_platform.graph import build_graph
from concept_platform.layer_agents import create_layer_agent_node
from concept_platform.rule_checks import ConflictCheckService, ConflictRuleEngine, make_conflict_check_node
from concept_platform.state import NodeStatus, RunState

MANIFEST = "sha256:workflow-manifest"
PROJECT = "project-a"
CONCEPT = "concept-workflow"

MIRA_SENTENCES = (
    "面向一线城市高频短途通勤的纯电紧凑 SUV，强调短前后悬与长轴距带来的座舱空间感。"
    "外观采用低风阻水滴形轮廓、隐藏式门把手与主动进气格栅，但需保留碰撞传力通道与维修可达性。"
    "座舱采用 2+1 布局，保留少量物理按键，关注 H30/H61 人体工学与上下车便利性。"
    "动力系统为单电机后驱加可选四驱，电压平台需与电池和高压附件保持一致，并控制成本增量。"
    "电池包布置在地板下，需同时满足满载离地间隙、底部防护、快充倍率与热管理冷却能力。"
    "电子电气架构采用区域控制器，预留 30% 骨干网带宽余量，并给出 L2+ 功能的冗余需求。"
    "热管理需覆盖冬季续航衰减、电芯温差与前端进风面积，法规只输出检查项不输出合规结论。"
)

DOMAINS = ("body", "powertrain", "cabin", "chassis", "adas", "ee")


def base_proposal() -> dict[str, Any]:
    return {
        "project_id": PROJECT,
        "concept_id": CONCEPT,
        "concept_version": "brief-v1",
        "context_manifest_hash": MANIFEST,
        "status": "assumption",
        "summary": "Detailed concept-stage engineering statement.",
        "evidence_refs": [],
        "model_refs": [],
        "assumptions": ["All numbers are concept-stage assumptions pending registered tools."],
        "risks": ["Deterministic validation is still required."],
        "questions": [],
    }


def design_decision(key: str) -> dict[str, Any]:
    return {
        "decision_id": key,
        "choice": f"{key}: adopt the packaging-first architecture direction " + "c" * 30,
        "rationale": f"{key}: rationale links package, mass and cost consequences " + "r" * 40,
        "tradeoff": f"{key}: tradeoff gives up secondary styling freedom " + "t" * 30,
        "rejected_alternatives": ["Rejected because it breaks the frozen brief."],
        "evidence_class": "ASSUMED",
        "source_ids": [],
    }


def vehicle_target(key: str) -> dict[str, Any]:
    return {
        "target_id": key,
        "metric": key,
        "target_text": f"{key}: target with baseline and operating condition " + "v" * 30,
        "baseline": "frozen brief",
        "unit": "mm",
        "evidence_class": "ASSUMED",
        "source_ids": [],
    }


def description_payload() -> dict[str, Any]:
    return {
        **base_proposal(),
        "document_title": "Compact electric SUV concept description",
        "positioning": "Target market and usage conditions for a compact urban SUV " + "p" * 70,
        "design_thesis": "The thesis prioritizes cabin package while preserving crash paths " + "s" * 90,
        "architecture_decisions": [design_decision("D1"), design_decision("D2")],
        "vehicle_level_targets": [vehicle_target("T1"), vehicle_target("T2"), vehicle_target("T3")],
        "domain_briefs": [
            {
                "domain_id": domain,
                "scope": f"{domain} scope with explicit in-domain boundary " + "d" * 30,
                "required_decisions": ["State the architecture decision and its rationale."],
                "interfaces": ["Declare interface needs without claiming other domains' results."],
                "constraints": ["Do not output unverified engineering results."],
                "evidence_class": "ASSUMED",
            }
            for domain in DOMAINS
        ],
        "validation_plan": ["Check package hard points with a registered tool."],
    }


def one_idea(idea_id: str) -> dict[str, Any]:
    return {
        "idea_id": idea_id,
        "title": f"Urban package-first electric SUV: {idea_id}",
        "design_principle": "Package and crash path are co-optimized before styling " + "i" * 60,
        "detailed_description": (
            "This idea combines a short front/rear overhang, long wheelbase and a "
            "floor battery pack. It defines body, cabin, chassis, powertrain, "
            "EE and ADAS interfaces explicitly. " + "e" * 220
        ),
        "architecture_decisions": [design_decision("I1"), design_decision("I2")],
        "domain_focus": [
            {
                "domain_id": domain,
                "focus": f"{domain} concrete architecture focus and tradeoff " + "f" * 30,
                "required_decisions": ["State the in-domain decision and rationale."],
                "handoff_expectations": ["Provide one directional property impact."],
            }
            for domain in DOMAINS
        ],
        "target_deltas": [vehicle_target("V1"), vehicle_target("V2")],
        "differentiators": ["Short overhang package.", "Integrated thermal strategy."],
        "benefits": ["Cabin room advantage."],
        "tradeoffs": ["Battery thickness versus floor height."],
        "risks": ["Package assumption needs registered check."],
        "validation_items": ["Run package and mass tools."],
        "evidence_refs": [],
        "model_refs": [],
    }


def idea_payload() -> dict[str, Any]:
    return {
        **base_proposal(),
        "description_ref": "placeholder",
        "description_version": "description:placeholder",
        "ideas": [one_idea("idea-urban-package"), one_idea("idea-thermal-first")],
    }


class DynamicIdeaAdapter:
    async def complete(self, request):
        payload = idea_payload()
        payload["description_ref"] = request.task_input["description_ref"]
        payload["description_version"] = request.task_input["description_version"]
        return ProviderResponse(structured_output=payload, model_version="mock-v1")


def executor(
    agent_id: str,
    version: str,
    input_schema,
    output_schema,
    response: dict[str, Any] | None = None,
    adapter=None,
) -> AgentExecutor:
    agents = AgentRegistry()
    agents.register(
        AgentDefinition(
            agent_id=agent_id,
            version=version,
            input_schema=input_schema,
            output_schema=output_schema,
            prompt_template_version="smoke-v1",
            system_instruction="Produce a complete concept-stage engineering document.",
            provider_id="mock",
            model_id=f"{agent_id}-mock",
            model_version="mock-v1",
            context_scope=frozenset({"brief", "description", "idea"}),
        )
    )
    providers = ProviderRegistry()
    selected = adapter or MockProvider(
        [ProviderResponse(structured_output=response, model_version="mock-v1")]
    )
    providers.register("mock", f"{agent_id}-mock", "mock-v1", selected)
    return AgentExecutor(agents, providers)


class StubRAG:
    def __init__(self) -> None:
        self.calls = 0

    def retrieve(self, query: str, *, top_k: int = 8) -> tuple[RetrievedEvidence, ...]:
        self.calls += 1
        return (
            RetrievedEvidence(
                evidence_id="ev-package",
                project_id=PROJECT,
                version="v1",
                context_manifest_hash=MANIFEST,
                text="短前后悬与长轴距的座舱空间权衡。",
                domain="body",
            ),
            RetrievedEvidence(
                evidence_id="ev-thermal",
                project_id=PROJECT,
                version="v1",
                context_manifest_hash=MANIFEST,
                text="电池包厚度与满载离地间隙的共同约束。",
                domain="powertrain",
            ),
        )


#: One demo value per vehicle KPI; None = wheelbase pair overridden by caller.
KPI_DEMO_VALUES: dict[str, tuple[tuple[str, Any], ...]] = {
    "body": (
        ("body.wheelbase_mm", None),
        ("body.overall_width_mm", 1890),
        ("body.overall_height_mm", 1620),
        ("body.cd", 0.30),
        ("body.min_ground_clearance_mm_gvw", 160),
    ),
    "cabin": (
        ("cabin.h30_mm", 300),
        ("cabin.h61_mm", 1000),
        ("cabin.luggage_volume_l", 480),
    ),
    "powertrain": (
        ("powertrain.drive_peak_power_kw", 160),
        ("powertrain.energy_usable_kwh", 60),
        ("powertrain.energy_consumption_kwh_100km", 15.5),
        ("powertrain.energy_pack_bottom_clearance_mm_gvw", 170),
        ("powertrain.hv_platform_v", 400),
    ),
    "chassis": (
        ("chassis.wheelbase_mm", None),
        ("chassis.tire_outer_y_mm", 940),
        ("chassis.steering_redundancy_defined", True),
        ("chassis.braking_redundancy_defined", True),
    ),
    "adas": (
        ("adas.automation_level", "L2+"),
        ("adas.required_compute_tops", 120),
        ("adas.sensor_raw_bandwidth_gbps", 2.5),
    ),
    "ee": (
        ("ee.network_bandwidth_gbps", 10),
        ("ee.adas_compute_tops", 150),
        ("ee.hv_platform_v", 400),
        ("ee.power_redundancy_defined", True),
    ),
}


def layer_claim(domain: str, subject: str, value: Any) -> dict[str, Any]:
    return {
        "subject": subject,
        "value": value,
        "unit": "mm" if "_mm" in subject else "",
        "baseline": "GVW" if subject.endswith("_gvw") else "concept",
        "evidence_class": "ASSUMED",
        "confidence": "LOW",
        "statement": f"{subject} is an ASSUMED concept-stage value from the {domain} domain.",
    }


def domain_output(domain: str, wheelbase: int | None = None) -> dict[str, Any]:
    claims: list[dict[str, Any]] = []
    for subject, value in KPI_DEMO_VALUES.get(domain, ()):
        if value is None:
            value = wheelbase or (2900 if domain == "body" else 2800)
        claims.append(layer_claim(domain, subject, value))
    return {
        **base_proposal(),
        "layer_id": domain,
        "domain": domain,
        "summary": (
            f"{domain} architecture report: the chosen design is described with its affected "
            "hardware and one in-domain engineering trade-off. All values are ASSUMED."
        ),
        "property_impacts": [
            {
                "property_id": "package_space",
                "description": f"{domain} hands off one package impact.",
                "engineering_implications": "Needs deterministic package verification.",
                "evidence_class": "ASSUMED",
                "source_ids": [],
                "confidence": "LOW",
            }
        ],
        "claims": claims,
        "overall_assessment": "FEASIBLE_WITH_CONDITIONS",
    }


def router_output() -> dict[str, Any]:
    return {
        **base_proposal(),
        "reasoning": "The concept touches every registered domain, so all six tools are called.",
        "tool_calls": [
            {"tool_name": domain, "arguments": {"focus": f"{domain} architecture and tradeoff"}}
            for domain in DOMAINS
        ],
    }


@pytest.mark.asyncio
async def test_full_front_to_conflict_flow_is_smooth(tmp_path) -> None:
    store = LocalArtifactStore(tmp_path)
    rag = StubRAG()
    description_service = DescriptionService(
        executor=executor(
            DESCRIPTION_AGENT_ID,
            "description-v1",
            DescriptionInput,
            ConceptDescription,
            description_payload(),
        ),
        artifact_store=store,
        rag=rag,
    )
    idea_service = IdeaService(
        executor=executor(
            IDEA_AGENT_ID,
            "idea-v1",
            IdeaInput,
            IdeaProposal,
            adapter=DynamicIdeaAdapter(),
        ),
        artifact_store=store,
        idea_budget=2,
    )

    # The router selects all six tools; the platform runs them in handoff waves:
    # body+ee, then cabin, powertrain, chassis and adas. Regeneration runs body
    # before chassis because chassis consumes body's handoff.
    wave_order = ("body", "ee", "cabin", "powertrain", "chassis", "adas")
    layer_responses = [ProviderResponse(structured_output=router_output(), model_version="mock-v1")]
    layer_responses.extend(
        ProviderResponse(structured_output=domain_output(domain), model_version="mock-v1")
        for domain in wave_order
    )
    layer_responses.append(
        ProviderResponse(structured_output=domain_output("body", 2900), model_version="mock-v1")
    )
    layer_responses.append(
        ProviderResponse(structured_output=domain_output("chassis", 2900), model_version="mock-v1")
    )
    layer_adapter = MockProvider(layer_responses)

    engine = ConflictRuleEngine.from_file()
    overrides = {
        "description_agent": make_description_node(description_service),
        "description_confirmation": make_description_confirmation_node(description_service),
        "idea_agent": make_idea_node(idea_service),
        "idea_selection": make_idea_selection_node(idea_service),
        "layer_agent": create_layer_agent_node(
            adapter=layer_adapter, model_version="mock-v1"
        ),
        "conflict_check": make_conflict_check_node(
            ConflictCheckService(engine=engine, artifact_store=store)
        ),
    }
    graph = build_graph(checkpointer=InMemorySaver(), node_overrides=overrides)
    config = {"configurable": {"thread_id": "workflow-smoke"}}
    initial: RunState = {
        "run_id": "run-workflow-smoke",
        "brief_version": "brief-v1",
        "context_manifest_hash": MANIFEST,
        "node_status": {},
        "coverage": {
            "project_id": PROJECT,
            "concept_id": CONCEPT,
            "user_input": MIRA_SENTENCES,
            "vehicle_class": "suv",
            "variant": "progressive",
        },
        "result_ids": [],
        "approval_version": None,
        "pending_writes": [],
    }

    paused = await graph.ainvoke(initial, config)
    assert paused["__interrupt__"][0].value["kind"] == "description_confirmation"
    description_ref = paused["coverage"]["description_ref"]
    description_artifact = await store.get_json(description_ref)
    document = description_artifact["document"]
    assert rag.calls == 1
    assert len(document["architecture_decisions"]) == 2
    assert len(document["domain_briefs"]) == 6
    assert len(document["positioning"]) > 80
    assert len(document["design_thesis"]) > 120
    assert document["positioning"] != document["design_thesis"]
    assert len({item["choice"] for item in document["architecture_decisions"]}) == 2

    resumed = await graph.ainvoke(Command(resume={"action": "confirm"}), config)
    assert resumed["__interrupt__"][0].value["kind"] == "idea_selection"
    idea_ref = resumed["coverage"]["idea_refs"][0]
    idea = (await store.get_json(idea_ref))["idea"]
    assert len(idea["domain_focus"]) == 6
    assert {item["domain_id"] for item in idea["domain_focus"]} == set(DOMAINS)
    assert len(idea["detailed_description"]) > 200
    assert len(idea["architecture_decisions"]) == 2
    assert len(idea["differentiators"]) >= 2

    final = await graph.ainvoke(Command(resume={"idea_id": "idea-urban-package"}), config)

    first_trace = await store.get_json(description_ref)
    assert first_trace["artifact_kind"] == "concept_description"
    assert final["node_status"]["description_agent"] is NodeStatus.ASSUMPTION
    assert final["node_status"]["idea_agent"] is NodeStatus.ASSUMPTION
    assert final["node_status"]["idea_selection"] is NodeStatus.SUPPORTED
    assert final["node_status"]["layer_agent"] is NodeStatus.ASSUMPTION
    assert final["node_status"]["conflict_check"] is NodeStatus.SUPPORTED

    assert final["coverage"]["conflict_round"] == 1
    assert final["coverage"]["conflict_decision"] == "PASS"
    assert final["coverage"]["conflict_regeneration_requested"] is False
    trace = final["coverage"]["layer_agent_trace"]
    assert set(trace["tool_results"]) == set(DOMAINS)
    assert {item["tool_name"] for item in trace["tool_calls"]} == {"body", "chassis"}
    assert set(trace["regeneration_targets"]) == {"body", "chassis"}
    assert trace["revision_round"] == 1
    assert trace["handoff_waves"] == [["body"], ["chassis"]]
    assert trace["frozen_handoffs"] == ["adas", "cabin", "ee", "powertrain"]
    assert trace["duplicate_tool_calls"] == []
    assert set(final["coverage"]["layer_handoff_ledger"]) == set(DOMAINS)
    assert set(final["coverage"]["layer_agent_assessments"]) == set(DOMAINS)

    report = await store.get_json(final["coverage"]["conflict_report_ref"])
    evaluations = report["report"]["evaluations"]
    wheelbase = next(item for item in evaluations if item["rule_id"] == "RULE-PKG-114")
    assert wheelbase["decision"] == "PASS"


@pytest.mark.asyncio
async def test_missing_key_metrics_trigger_one_contract_repair() -> None:
    complete = domain_output("body")
    partial = {
        **complete,
        "claims": [
            claim
            for claim in complete["claims"]
            if claim["subject"] in {"body.wheelbase_mm", "body.cd"}
        ],
    }
    adapter = MockProvider(
        [
            ProviderResponse(
                structured_output={
                    **base_proposal(),
                    "reasoning": "Only body is needed for this probe.",
                    "tool_calls": [
                        {"tool_name": "body", "arguments": {"focus": "package"}}
                    ],
                },
                model_version="mock-v1",
            ),
            ProviderResponse(structured_output=partial, model_version="mock-v1"),
            ProviderResponse(structured_output=complete, model_version="mock-v1"),
        ]
    )
    node = create_layer_agent_node(
        adapter=adapter, model_version="mock-v1", claim_contract_repair=True
    )
    state: RunState = {
        "run_id": "repair-run",
        "brief_version": "brief-v1",
        "context_manifest_hash": MANIFEST,
        "node_status": {},
        "coverage": {
            "project_id": PROJECT,
            "concept_id": CONCEPT,
            "selected_concept": "A concept that needs a body package study.",
        },
        "result_ids": [],
        "approval_version": None,
        "pending_writes": [],
    }

    result = await node(state)
    assert result["node_status"]["layer_agent"] is NodeStatus.ASSUMPTION
    body = result["coverage"]["layer_agent_trace"]["tool_results"]["body"]
    assert body["missing_key_metrics"] == []
    subjects = {claim["subject"] for claim in body["assessment"]["claims"]}
    assert {
        "body.wheelbase_mm",
        "body.overall_width_mm",
        "body.overall_height_mm",
        "body.cd",
        "body.min_ground_clearance_mm_gvw",
    } <= subjects


@pytest.mark.asyncio
async def test_unknown_values_trigger_one_contract_repair() -> None:
    complete = domain_output("body")
    placeholder = {
        **complete,
        "claims": [
            {**claim, "value": "UNKNOWN"} for claim in complete["claims"]
        ],
    }
    adapter = MockProvider(
        [
            ProviderResponse(
                structured_output={
                    **base_proposal(),
                    "reasoning": "Only body is needed for this probe.",
                    "tool_calls": [
                        {"tool_name": "body", "arguments": {"focus": "package"}}
                    ],
                },
                model_version="mock-v1",
            ),
            ProviderResponse(structured_output=placeholder, model_version="mock-v1"),
            ProviderResponse(structured_output=complete, model_version="mock-v1"),
        ]
    )
    node = create_layer_agent_node(
        adapter=adapter, model_version="mock-v1", claim_contract_repair=True
    )
    state: RunState = {
        "run_id": "repair-unknown-run",
        "brief_version": "brief-v1",
        "context_manifest_hash": MANIFEST,
        "node_status": {},
        "coverage": {
            "project_id": PROJECT,
            "concept_id": CONCEPT,
            "selected_concept": "A concept that needs a body package study.",
        },
        "result_ids": [],
        "approval_version": None,
        "pending_writes": [],
    }

    result = await node(state)
    body = result["coverage"]["layer_agent_trace"]["tool_results"]["body"]
    assert body["missing_key_metrics"] == []
    values = [claim["value"] for claim in body["assessment"]["claims"]]
    assert all(value not in (None, "UNKNOWN") for value in values)


@pytest.mark.asyncio
async def test_placeholders_after_repair_get_platform_fallbacks() -> None:
    complete = domain_output("body")
    placeholder = {
        **complete,
        "claims": [
            {**claim, "value": "UNKNOWN"} for claim in complete["claims"]
        ],
    }
    adapter = MockProvider(
        [
            ProviderResponse(
                structured_output={
                    **base_proposal(),
                    "reasoning": "Only body is needed for this probe.",
                    "tool_calls": [
                        {"tool_name": "body", "arguments": {"focus": "package"}}
                    ],
                },
                model_version="mock-v1",
            ),
            ProviderResponse(structured_output=placeholder, model_version="mock-v1"),
            ProviderResponse(structured_output=placeholder, model_version="mock-v1"),
        ]
    )
    node = create_layer_agent_node(
        adapter=adapter, model_version="mock-v1", claim_contract_repair=True
    )
    state: RunState = {
        "run_id": "fallback-run",
        "brief_version": "brief-v1",
        "context_manifest_hash": MANIFEST,
        "node_status": {},
        "coverage": {
            "project_id": PROJECT,
            "concept_id": CONCEPT,
            "selected_concept": "A concept with no committed body numbers.",
        },
        "result_ids": [],
        "approval_version": None,
        "pending_writes": [],
    }

    result = await node(state)
    body = result["coverage"]["layer_agent_trace"]["tool_results"]["body"]
    assert body["missing_key_metrics"] == []
    assert body["contract_repair_attempts"] == 1
    assert set(body["platform_default_claims"]) == {
        "body.wheelbase_mm",
        "body.overall_width_mm",
        "body.overall_height_mm",
        "body.cd",
        "body.min_ground_clearance_mm_gvw",
    }
    fallback_values = {
        claim["subject"]: claim
        for claim in body["assessment"]["claims"]
        if claim["evidence_class"] == "PLATFORM_DEFAULT"
    }
    assert set(fallback_values) == set(body["platform_default_claims"])
    assert all(value["value"] not in (None, "UNKNOWN") for value in fallback_values.values())
