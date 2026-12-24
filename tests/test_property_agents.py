"""Tests for the multi-property property_agent node and the user_review gate."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from concept_platform.agents import (
    AgentBackendValidationError,
    MockProvider,
    ProviderResponse,
)
from concept_platform.engineering_knowledge import PROPERTY_RUBRICS
from concept_platform.graph import make_user_review_node
from concept_platform.property_agent import (
    DEFAULT_MODEL_VERSION,
    DEFAULT_PROPERTY_IDS,
    create_property_agents_node,
    create_property_nodes,
)
from concept_platform.state import NodeStatus, RunState

CONCEPT = "短前后悬长轴距纯电 SUV，强调座舱空间、碰撞安全与成本控制。"
MASS_BASIS = "钢铝混合车身使整车质量增加 35 kg。"
COST_BASIS = "铝制车身使单车材料成本增加 1200 元。"


def _state() -> RunState:
    impact = {
        "property_id": "mass",
        "description": MASS_BASIS,
        "evidence_class": "INFERRED",
        "source_ids": [],
        "engineering_implications": "材料变化会传导到整车质量。",
        "confidence": "MEDIUM",
    }
    cost_impact = {
        "property_id": "cost_mek",
        "description": COST_BASIS,
        "evidence_class": "ASSUMED",
        "source_ids": [],
        "engineering_implications": "单车材料成本上升。",
        "confidence": "LOW",
        "delta_value": 1200.0,
        "delta_unit": "CNY",
        "delta_basis": "per_vehicle",
        "reuse_declaration": "沿用现有铝车身模具。",
    }
    return {
        "run_id": "run-property-multi",
        "brief_version": "brief-v1",
        "context_manifest_hash": "sha256:demo",
        "node_status": {},
        "coverage": {
            "project_id": "demo-project",
            "concept_id": "demo-concept",
            "concept_version": "brief-v1",
            "selected_concept": CONCEPT,
            "layer_agent_trace": {
                "tool_calls": [
                    {
                        "tool_name": "body",
                        "arguments": {"focus": "轻量化与成本取舍"},
                        "status": "supported",
                    }
                ],
                "tool_results": {
                    "body": {
                        "status": "supported",
                        "summary": "车身给出质量与成本影响。",
                        "directives": [],
                        "evidence_refs": [],
                        "assessment": {
                            "layer_id": "body",
                            "directives": [],
                            "property_impacts": [impact, cost_impact],
                        },
                    }
                },
            },
        },
        "result_ids": [],
        "approval_version": None,
        "pending_writes": [],
    }


def _proposal(property_id: str, basis: str) -> dict[str, Any]:
    return {
        "project_id": "demo-project",
        "concept_id": "demo-concept",
        "concept_version": "brief-v1",
        "context_manifest_hash": "sha256:demo",
        "status": "assumption",
        "summary": f"{property_id} 评估摘要。",
        "aggregation_summary": f"{property_id} 仅有假设依据。",
        "target_comparison": "未提供注册目标，不能判定达标。",
        "rubric_result": "CONDITIONAL",
        "confidence": "LOW",
        "property_id": property_id,
        "properties": [
            {
                "property_id": f"prop-{property_id}",
                "name": f"{property_id} 影响",
                "status": "assumption",
                "source_domains": ["body"],
                "basis": [basis],
                "rationale": "依据车身 assessment 的定性影响。",
                "validation_items": ["等待确定性数据替换。"],
            }
        ],
    }


def test_default_property_ids_include_cost_mek_and_are_registered() -> None:
    assert "cost_mek" in DEFAULT_PROPERTY_IDS
    assert set(DEFAULT_PROPERTY_IDS) <= set(PROPERTY_RUBRICS)


def test_multi_property_node_runs_each_rubric_with_its_own_impacts() -> None:
    provider = MockProvider(
        [
            ProviderResponse(
                structured_output=_proposal("mass", MASS_BASIS),
                model_version=DEFAULT_MODEL_VERSION,
            ),
            ProviderResponse(
                structured_output=_proposal("cost_mek", COST_BASIS),
                model_version=DEFAULT_MODEL_VERSION,
            ),
        ]
    )
    node = create_property_agents_node(adapter=provider, property_ids=("mass", "cost_mek"))
    patch = asyncio.run(node(_state()))

    assert [request.task_input["property_id"] for request in provider.requests] == [
        "mass",
        "cost_mek",
    ]
    cost_request = provider.requests[1].task_input
    assert cost_request["rubric"]["property_id"] == "cost_mek"
    assert [impact["property_id"] for impact in cost_request["layer_assessments"][0]["property_impacts"]] == [
        "cost_mek"
    ]
    assert patch["node_status"]["property_agent"] is NodeStatus.ASSUMPTION
    traces = patch["coverage"]["property_agent_traces"]
    assert set(traces) == {"mass", "cost_mek"}
    assert traces["cost_mek"]["property_id"] == "cost_mek"
    merged = patch["coverage"]["property_agent_trace"]
    assert merged["property_ids"] == ["mass", "cost_mek"]
    assert merged["rubric_result"] == "CONDITIONAL"
    assert {item["rubric_property_id"] for item in merged["properties"]} == {"mass", "cost_mek"}


def test_one_property_backend_failure_blocks_only_that_property() -> None:
    class FailingCostAdapter:
        def __init__(self) -> None:
            self.requests: list[Any] = []

        async def complete(self, request):
            self.requests.append(request)
            if request.task_input["property_id"] == "cost_mek":
                raise AgentBackendValidationError("cost schema rejected")
            return ProviderResponse(
                structured_output=_proposal("mass", MASS_BASIS),
                model_version=DEFAULT_MODEL_VERSION,
            )

    node = create_property_agents_node(
        adapter=FailingCostAdapter(), property_ids=("mass", "cost_mek")
    )
    patch = asyncio.run(node(_state()))

    assert patch["node_status"]["property_agent"] is NodeStatus.BLOCKED
    traces = patch["coverage"]["property_agent_traces"]
    assert traces["mass"]["properties"]
    assert traces["cost_mek"]["reason"] == "cost schema rejected"
    assert patch["coverage"]["errors"] == [
        {
            "source": "property_agent",
            "property_id": "cost_mek",
            "status": "blocked",
            "reason": "cost schema rejected",
        }
    ]


def test_property_nodes_map_covers_every_default_property() -> None:
    class IdleAdapter:
        async def complete(self, request):  # pragma: no cover - never called
            raise AssertionError("adapter is not called while building nodes")

    nodes = create_property_nodes(adapter=IdleAdapter())
    assert set(nodes) == set(DEFAULT_PROPERTY_IDS)


def test_unknown_property_id_is_rejected_before_any_call() -> None:
    class IdleAdapter:
        async def complete(self, request):  # pragma: no cover - never called
            raise AssertionError("adapter is not called while building nodes")

    with pytest.raises(ValueError, match="Unregistered property_id"):
        create_property_nodes(adapter=IdleAdapter(), property_ids=("bom_cost",))


def test_user_review_node_records_the_gate_without_granting_approval() -> None:
    patch = asyncio.run(make_user_review_node()(_state()))
    assert patch == {"node_status": {"user_review": NodeStatus.SUPPORTED}}
    assert "expert_review" not in patch["node_status"]
    assert "approval_version" not in patch
