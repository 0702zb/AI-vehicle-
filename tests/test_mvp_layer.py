"""End-to-end checks for the MVP assembly: full dispatch, no router."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from concept_platform.agents import MockProvider, ProviderResponse
from concept_platform.artifacts import LocalArtifactStore
from concept_platform.domains import (
    DOMAIN_HANDOFF_FIELDS,
    MVP_ACTIVE_DOMAINS,
    DomainId,
    build_agent_knowledge_provider,
    build_mvp_domain_layer,
    build_mvp_executor,
    domain_graph_snapshot,
    initial_domain_state,
    make_mvp_layer_agent_node,
)
from concept_platform.presentation import build_cost_view
from concept_platform.state import NodeStatus

MANIFEST = "sha256:" + "a" * 64
PROJECT = "project-1"
CONCEPT = "concept-1"
CONCEPT_VERSION = "concept-v3"
ENVELOPE = ("sha256:" + "c" * 64,)


COST_IMPACT = {
    "property_id": "cost_mek",
    "description": "座舱屏与内饰材料升级带来单车成本增量。",
    "engineering_implications": "需采购按 BOM 科目确认。",
    "evidence_class": "ASSUMED",
    "confidence": "LOW",
    "source_ids": [],
    "delta_value": 820.0,
    "delta_unit": "CNY",
    "delta_basis": "per_vehicle",
}


def proposal(domain: DomainId, *, impacts: Sequence[dict[str, Any]] = ()) -> ProviderResponse:
    return ProviderResponse(
        structured_output={
            "project_id": PROJECT,
            "concept_id": CONCEPT,
            "concept_version": CONCEPT_VERSION,
            "context_manifest_hash": MANIFEST,
            "status": "supported",
            "summary": f"{domain.value} summary",
            "domain": domain.value,
            "handoff": {name: f"{name}-value" for name in DOMAIN_HANDOFF_FIELDS[domain]},
            "property_impacts": list(impacts),
            "evidence_refs": [],
            "model_refs": [],
            "assumptions": [],
            "risks": [],
            "questions": [],
        },
        model_version="v1",
    )


def make_runtime(
    tmp_path: Path,
    responses: Sequence[ProviderResponse],
    *,
    envelope: Sequence[str] = ENVELOPE,
) -> tuple[Any, MockProvider, LocalArtifactStore]:
    mock = MockProvider(responses)
    executor = build_mvp_executor(mock, provider_id="mock", model_id="mock-1", model_version="v1")
    store = LocalArtifactStore(tmp_path / "objects")
    graph = build_mvp_domain_layer(
        executor=executor,
        artifact_store=store,
        knowledge=build_agent_knowledge_provider(),
        envelope_refs=envelope,
        as_of="2026-12-02",
    )
    return graph, mock, store


def domain_state() -> dict[str, Any]:
    return initial_domain_state(
        project_id=PROJECT,
        concept_id=CONCEPT,
        concept_version=CONCEPT_VERSION,
        context_manifest_hash=MANIFEST,
        task_query="C 级纯电 SUV，二加一座舱，城市通勤",
        market="CN",
        model_versions={},
    )


def run_state() -> dict[str, Any]:
    return {
        "run_id": "run-1",
        "brief_version": CONCEPT_VERSION,
        "context_manifest_hash": MANIFEST,
        "node_status": {},
        "coverage": {
            "project_id": PROJECT,
            "concept_id": CONCEPT,
            "market": "CN",
            "selected_concept": "C 级纯电 SUV，二加一座舱，城市通勤",
        },
        "result_ids": [],
        "approval_version": None,
        "pending_writes": [],
    }


def test_the_mvp_subgraph_builds_every_active_domain_without_a_router(
    tmp_path: Path,
) -> None:
    nodes, _ = domain_graph_snapshot(
        build_mvp_domain_layer(
            executor=build_mvp_executor(
                MockProvider([]), provider_id="mock", model_id="m", model_version="v1"
            ),
            artifact_store=LocalArtifactStore(tmp_path / "objects"),
            knowledge=build_agent_knowledge_provider(),
            envelope_refs=ENVELOPE,
        ),
        active_domains=MVP_ACTIVE_DOMAINS,
    )

    assert set(nodes) == {"dispatch", "halt", "body", "cockpit", "powertrain"}
    assert {domain.value for domain in MVP_ACTIVE_DOMAINS} == {"body", "cockpit", "powertrain"}


async def test_every_active_domain_runs_then_reports_a_status(tmp_path: Path) -> None:
    graph, mock, _ = make_runtime(
        tmp_path,
        [proposal(DomainId.COCKPIT), proposal(DomainId.POWERTRAIN)],
    )

    result = await graph.ainvoke(domain_state(), {"recursion_limit": 50})

    assert len(mock.requests) == 2
    assert set(result["domain_status"]) == {"body", "cockpit", "powertrain"}
    assert set(result["domain_status"].values()) == {NodeStatus.SUPPORTED}


async def test_the_cockpit_prompt_carries_cross_cutting_knowledge(tmp_path: Path) -> None:
    graph, mock, _ = make_runtime(
        tmp_path,
        [proposal(DomainId.COCKPIT), proposal(DomainId.POWERTRAIN)],
    )

    await graph.ainvoke(domain_state(), {"recursion_limit": 50})

    evidence_block = mock.requests[0].task_input["evidence_block"]
    assert "AK-interior#1" in evidence_block
    assert "AK-thermal#1" in evidence_block
    assert "AK-conflict#1" in evidence_block


async def test_a_missing_envelope_blocks_the_chain_instead_of_inventing_one(
    tmp_path: Path,
) -> None:
    graph, mock, _ = make_runtime(
        tmp_path,
        [proposal(DomainId.COCKPIT), proposal(DomainId.POWERTRAIN)],
        envelope=(),
    )

    result = await graph.ainvoke(domain_state(), {"recursion_limit": 50})

    assert mock.requests == []
    assert result["domain_status"]["body"] is NodeStatus.BLOCKED
    assert result["domain_status"]["cockpit"] is NodeStatus.BLOCKED
    assert result["domain_status"]["powertrain"] is NodeStatus.BLOCKED


async def test_the_platform_node_returns_a_rollup_not_prose(tmp_path: Path) -> None:
    mock = MockProvider([proposal(DomainId.COCKPIT), proposal(DomainId.POWERTRAIN)])
    node = make_mvp_layer_agent_node(
        executor=build_mvp_executor(
            mock, provider_id="mock", model_id="mock-1", model_version="v1"
        ),
        artifact_store=LocalArtifactStore(tmp_path / "objects"),
        knowledge=build_agent_knowledge_provider(),
        envelope_refs=ENVELOPE,
        as_of="2026-12-02",
    )

    update = await node(run_state())

    assert update["node_status"]["layer_agent"] is NodeStatus.SUPPORTED
    payload = update["coverage"]["domain_layer"]
    assert set(payload["domain_status"]) == {"body", "cockpit", "powertrain"}
    assert "proposal" not in str(payload)


async def test_the_platform_node_fails_closed_on_incomplete_state(tmp_path: Path) -> None:
    node = make_mvp_layer_agent_node(
        executor=build_mvp_executor(
            MockProvider([]), provider_id="mock", model_id="m", model_version="v1"
        ),
        artifact_store=LocalArtifactStore(tmp_path / "objects"),
        knowledge=build_agent_knowledge_provider(),
        envelope_refs=ENVELOPE,
    )
    broken = run_state()
    broken["coverage"] = {"selected_concept": "concept text only"}

    update = await node(broken)

    assert update["node_status"]["layer_agent"] is NodeStatus.FAIL
    assert update["coverage"]["domain_layer"]["error_type"] == "ValueError"


async def test_domain_facts_reach_the_rollup_so_the_cost_view_is_not_empty(
    tmp_path: Path,
) -> None:
    """A subgraph run must hand over facts, not only statuses.

    Before the facts channel existed, switching the runtime to this subgraph made the
    cost table render every domain as "not provided"; the projection could not tell
    "no domain measured cost" from "this runtime has nowhere to put it".
    """

    mock = MockProvider(
        [
            proposal(DomainId.COCKPIT, impacts=[COST_IMPACT]),
            proposal(DomainId.POWERTRAIN),
        ]
    )
    node = make_mvp_layer_agent_node(
        executor=build_mvp_executor(
            mock, provider_id="mock", model_id="mock-1", model_version="v1"
        ),
        artifact_store=LocalArtifactStore(tmp_path / "objects"),
        knowledge=build_agent_knowledge_provider(),
        envelope_refs=ENVELOPE,
        as_of="2026-12-02",
    )

    update = await node(run_state())
    payload = update["coverage"]["domain_layer"]

    assert payload["assessments"]["cockpit"]["property_impacts"][0]["property_id"] == "cost_mek"
    cost = build_cost_view({"coverage": update["coverage"]})
    assert cost["priced_domains"] == ["cockpit"]
    assert cost["partial_total"] == 820.0
    # Body is assembled deterministically, so it reports status and no cost fact. It
    # must still appear as a gap rather than vanish from the table.
    assert sorted(cost["missing_domains"]) == ["body", "powertrain"]


async def test_a_blocked_domain_contributes_no_facts(tmp_path: Path) -> None:
    """Absence of facts is reported by status, never by an empty impact list."""

    graph, _, _ = make_runtime(
        tmp_path,
        [proposal(DomainId.COCKPIT), proposal(DomainId.POWERTRAIN)],
        envelope=(),
    )

    result = await graph.ainvoke(domain_state(), {"recursion_limit": 50})

    assert result["domain_assessments"] == {}
