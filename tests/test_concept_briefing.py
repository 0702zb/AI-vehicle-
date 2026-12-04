from typing import Any

import pytest
from pydantic import ValidationError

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
    DESCRIPTION_AGENT_VERSION,
    IDEA_AGENT_ID,
    IDEA_AGENT_VERSION,
    ConceptDescription,
    DescriptionInput,
    DescriptionService,
    Idea,
    IdeaInput,
    IdeaProposal,
    IdeaService,
    make_idea_selection_node,
)
from concept_platform.state import NodeStatus, RunState

MANIFEST = "sha256:manifest-v1"


def state() -> RunState:
    return {
        "run_id": "run-briefing",
        "brief_version": "brief-v1",
        "context_manifest_hash": MANIFEST,
        "node_status": {},
        "coverage": {"project_id": "project-a", "concept_id": "concept-a"},
        "result_ids": [],
        "approval_version": None,
        "pending_writes": [],
    }


def scope() -> dict[str, Any]:
    return {
        "project_id": "project-a",
        "concept_id": "concept-a",
        "concept_version": "brief-v1",
        "context_manifest_hash": MANIFEST,
        "status": "assumption",
        "summary": "Detailed front-stage output.",
        "evidence_refs": [],
        "model_refs": [],
        "assumptions": [],
        "risks": [],
        "questions": [],
    }


def decision(prefix: str) -> dict[str, Any]:
    return {
        "decision_id": prefix,
        "choice": f"{prefix} architecture choice with explicit engineering direction " + "x" * 20,
        "rationale": f"{prefix} rationale explaining physics, packaging and cost consequences " + "y" * 30,
        "tradeoff": f"{prefix} tradeoff states what is given up and why it is acceptable " + "z" * 20,
        "rejected_alternatives": ["Rejected because it conflicts with the frozen brief."],
        "evidence_class": "ASSUMED",
        "source_ids": [],
    }


def target(prefix: str) -> dict[str, Any]:
    return {
        "target_id": prefix,
        "metric": prefix,
        "target_text": f"{prefix} target is stated with baseline, operating condition and unit " + "t" * 20,
        "baseline": "frozen brief",
        "unit": "mm",
        "evidence_class": "ASSUMED",
        "source_ids": [],
    }


def domain_brief(domain_id: str) -> dict[str, Any]:
    return {
        "domain_id": domain_id,
        "scope": f"{domain_id} scope with affected hardware and explicit in-domain boundary " + "d" * 20,
        "required_decisions": ["Confirm the architecture choice and its in-domain tradeoff."],
        "interfaces": ["Declare the required interface without claiming another domain's result."],
        "constraints": ["Do not output unverified engineering results."],
        "evidence_class": "ASSUMED",
    }


def description_payload() -> dict[str, Any]:
    return {
        **scope(),
        "document_title": "Urban electric concept description",
        "positioning": "Target market, user profile and usage conditions " + "p" * 60,
        "design_thesis": "The design thesis explains the chosen architecture and its consequences " + "s" * 80,
        "architecture_decisions": [decision("D1"), decision("D2")],
        "vehicle_level_targets": [target("T1"), target("T2"), target("T3")],
        "domain_briefs": [domain_brief("body"), domain_brief("chassis"), domain_brief("powertrain")],
        "validation_plan": ["Check package hard points with the registered tool."],
    }


def idea_payload(idea_id: str) -> dict[str, Any]:
    return {
        "idea_id": idea_id,
        "title": f"Idea {idea_id}",
        "design_principle": f"{idea_id} principle explains the engineering logic in detail " + "i" * 50,
        "detailed_description": f"{idea_id} detailed vehicle design document " + "e" * 220,
        "architecture_decisions": [decision("I1"), decision("I2")],
        "domain_focus": [
            {
                "domain_id": domain,
                "focus": f"{domain} focus with a concrete architecture decision " + "f" * 20,
                "required_decisions": ["State the in-domain decision and its rationale."],
                "handoff_expectations": ["Provide one directional property impact."],
            }
            for domain in ("body", "chassis", "powertrain")
        ],
        "target_deltas": [target("V1"), target("V2")],
        "differentiators": ["Differentiator one.", "Differentiator two."],
        "benefits": ["Benefit statement."],
        "tradeoffs": ["Tradeoff statement."],
        "risks": ["Risk statement."],
        "validation_items": ["Validation statement."],
        "evidence_refs": [],
        "model_refs": [],
    }


def idea_proposal(
    idea_ids: tuple[str, ...],
    description_ref: str = "sha256:description",
    description_version: str = "description:v1",
) -> dict[str, Any]:
    return {
        **scope(),
        "description_ref": description_ref,
        "description_version": description_version,
        "ideas": [idea_payload(idea_id) for idea_id in idea_ids],
    }


def executor_for(
    agent_id: str,
    output_schema,
    input_schema,
    response: dict[str, Any],
    version: str = "1.0",
) -> AgentExecutor:
    agents = AgentRegistry()
    agents.register(
        AgentDefinition(
            agent_id=agent_id,
            version=version,
            input_schema=input_schema,
            output_schema=output_schema,
            prompt_template_version="front-v1",
            system_instruction="Produce a complete vehicle design document.",
            provider_id="mock",
            model_id=f"{agent_id}-mock",
            model_version="mock-v1",
            context_scope=frozenset({"brief", "description", "idea"}),
        )
    )
    providers = ProviderRegistry()
    providers.register(
        "mock",
        f"{agent_id}-mock",
        "mock-v1",
        MockProvider([ProviderResponse(structured_output=response, model_version="mock-v1")]),
    )
    return AgentExecutor(agents, providers)


def test_front_stage_schemas_reject_shallow_documents() -> None:
    payload = description_payload()
    payload["positioning"] = "too short"
    with pytest.raises(ValidationError):
        ConceptDescription.model_validate(payload)

    idea = idea_payload("c1")
    idea["detailed_description"] = "too short"
    with pytest.raises(ValidationError):
        Idea.model_validate(idea)


@pytest.mark.asyncio
async def test_description_service_stores_a_detailed_versioned_artifact(tmp_path) -> None:
    store = LocalArtifactStore(tmp_path)
    service = DescriptionService(
        executor=executor_for(
            DESCRIPTION_AGENT_ID,
            ConceptDescription,
            DescriptionInput,
            description_payload(),
            version=DESCRIPTION_AGENT_VERSION,
        ),
        artifact_store=store,
        rag=None,
        agent_version=DESCRIPTION_AGENT_VERSION,
    )

    outcome = await service.generate(state(), "用户初始理念句子。")

    assert outcome.status is NodeStatus.ASSUMPTION
    assert outcome.description_version and outcome.description_version.startswith("description:")
    assert outcome.artifact_ref
    artifact = await store.get_json(outcome.artifact_ref)
    assert artifact["artifact_kind"] == "concept_description"
    assert len(artifact["document"]["architecture_decisions"]) == 2
    assert len(artifact["document"]["domain_briefs"]) == 3
    assert artifact["source_text"] == "用户初始理念句子。"


@pytest.mark.asyncio
async def test_idea_service_enforces_budget_and_stores_idea_versions(tmp_path) -> None:
    store = LocalArtifactStore(tmp_path)
    description = {
        "artifact_kind": "concept_description",
        "brief_version": "brief-v1",
        "context_manifest_hash": MANIFEST,
        "description_version": "description:v1",
        "document": description_payload(),
    }
    description_ref = await store.put_json(description)

    service = IdeaService(
        executor=executor_for(
            IDEA_AGENT_ID,
            IdeaProposal,
            IdeaInput,
            idea_proposal(
                ("c1", "c2"), description_ref, description["description_version"]
            ),
            version=IDEA_AGENT_VERSION,
        ),
        artifact_store=store,
        agent_version=IDEA_AGENT_VERSION,
        idea_budget=2,
    )
    run_state = state()
    run_state["coverage"]["description_confirmed_ref"] = description_ref
    outcome = await service.generate(run_state)

    assert outcome.status is NodeStatus.ASSUMPTION
    assert outcome.portfolio_ref and len(outcome.idea_refs) == 2
    portfolio = await store.get_json(outcome.portfolio_ref)
    assert portfolio["description_ref"] == description_ref
    first = await store.get_json(outcome.idea_refs[0])
    assert first["artifact_kind"] == "idea"
    assert first["idea_version"].startswith("idea:")
    assert first["idea"]["detailed_description"]

    over_budget = IdeaService(
        executor=executor_for(
            "idea-over",
            IdeaProposal,
            IdeaInput,
            idea_proposal(
                ("c1", "c2", "c3"), description_ref, description["description_version"]
            ),
            version=IDEA_AGENT_VERSION,
        ),
        artifact_store=store,
        agent_id="idea-over",
        agent_version=IDEA_AGENT_VERSION,
        idea_budget=2,
    )
    with pytest.raises(ValueError, match="budget"):
        await over_budget.generate(run_state)


@pytest.mark.asyncio
async def test_idea_selection_passes_detailed_brief_to_downstream_state(
    tmp_path, monkeypatch
) -> None:
    store = LocalArtifactStore(tmp_path)
    idea = {
        "artifact_kind": "idea",
        "idea_version": "idea:v1",
        "idea": idea_payload("c1"),
    }
    idea_ref = await store.put_json(idea)
    portfolio_ref = await store.put_json(
        {
            "artifact_kind": "idea_portfolio",
            "idea_refs": [idea_ref],
        }
    )
    monkeypatch.setattr(
        "langgraph.types.interrupt",
        lambda payload: {"idea_ref": idea_ref},
    )
    run_state = state()
    run_state["coverage"]["idea_portfolio_ref"] = portfolio_ref

    patch = await make_idea_selection_node(IdeaService(
        executor=executor_for(IDEA_AGENT_ID, IdeaProposal, IdeaInput, idea_proposal(("c1",))),
        artifact_store=store,
    ))(run_state)

    assert patch["node_status"]["idea_selection"] is NodeStatus.SUPPORTED
    brief = patch["coverage"]["selected_concept"]
    assert "Urban" in brief or "Idea c1" in brief
    assert "Vehicle-level targets" in brief
    assert "Architecture decisions" in brief
    assert patch["coverage"]["selected_idea_ref"] == idea_ref
