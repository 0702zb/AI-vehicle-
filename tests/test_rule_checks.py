from typing import Any

import pytest

from concept_platform.artifacts import LocalArtifactStore
from concept_platform.engineering_knowledge import PROPERTY_RUBRICS
from concept_platform.property_checks import PropertyCheckService, make_property_check_node
from concept_platform.rule_checks import (
    ConflictRuleEngine,
    ConflictCheckService,
    RuleCheckService,
    make_conflict_check_node,
    make_rule_check_node,
)
from concept_platform.state import NodeStatus, RunState

MANIFEST = "sha256:manifest-v1"


def claim(domain: str, subject: str, value: Any) -> dict[str, Any]:
    return {
        "domain": domain,
        "subject": subject,
        "value": value,
        "unit": "mm",
        "baseline": "frozen brief",
        "evidence_class": "ASSUMED",
        "confidence": "LOW",
        "statement": f"{subject} concept-stage value.",
    }


def state_with_claims() -> RunState:
    return {
        "run_id": "run-rules-yaml",
        "brief_version": "brief-v1",
        "context_manifest_hash": MANIFEST,
        "node_status": {},
        "coverage": {
            "project_id": "project-a",
            "concept_id": "concept-a",
            "vehicle_class": "sedan",
            "variant": "progressive",
            "layer_agent_trace": {
                "tool_results": {
                    "body": {
                        "assessment": {
                            "claims": [claim("body", "body.wheelbase_mm", 2900)],
                        }
                    },
                    "chassis": {
                        "assessment": {
                            "claims": [claim("chassis", "chassis.wheelbase_mm", 2800)],
                        }
                    },
                }
            },
        },
        "result_ids": [],
        "approval_version": None,
        "pending_writes": [],
    }


def test_catalog_loads_all_rules_and_detects_wheelbase_conflict() -> None:
    engine = ConflictRuleEngine.from_file()
    assert len(engine.rules) == 67

    outcome = engine.evaluate([])
    assert outcome.summary["UNKNOWN"] == 67

    claims = [
        claim("body", "body.wheelbase_mm", 2900),
        claim("chassis", "chassis.wheelbase_mm", 2800),
    ]
    outcome = engine.evaluate(claims)
    wheelbase = next(
        item for item in outcome.evaluations if item.rule_id == "RULE-PKG-114"
    )
    assert wheelbase.decision == "FAIL"
    assert wheelbase.severity == "MAJOR"
    assert wheelbase.deviation == 100
    assert any(item.rule_id == "RULE-PKG-114" for item in outcome.conflicts)
    assert "rerun:chassis" in outcome.next_actions
    assert outcome.decision == "REGENERATE"


@pytest.mark.asyncio
async def test_conflict_check_node_writes_detailed_report(tmp_path) -> None:
    store = LocalArtifactStore(tmp_path)
    service = ConflictCheckService(engine=ConflictRuleEngine.from_file(), artifact_store=store)
    patch = await make_conflict_check_node(service)(state_with_claims())

    assert patch["node_status"]["conflict_check"] is NodeStatus.SUPPORTED
    coverage = patch["coverage"]
    assert coverage["conflict_decision"] == "REGENERATE"
    assert coverage["conflict_round"] == 1
    assert coverage["conflict_regeneration_requested"] is True
    assert coverage["conflict_targets"] == ("body", "chassis")
    feedback = coverage["conflict_feedback"]
    assert set(feedback) == {"body", "chassis"}
    assert any(
        item["rule_id"] == "RULE-PKG-114" for item in feedback["chassis"]
    )
    report = await store.get_json(coverage["conflict_report_ref"])
    assert report["artifact_kind"] == "conflict_report"
    assert len(report["report"]["evaluations"]) == 67
    conflict = next(
        item
        for item in report["report"]["conflicts"]
        if item["rule_id"] == "RULE-PKG-114"
    )
    assert conflict["claims"]["body.wheelbase_mm"]["value"] == 2900
    assert conflict["required_relation"]
    assert conflict["standard_ref"]


@pytest.mark.asyncio
async def test_rule_check_node_clears_user_request_and_records_summary(tmp_path) -> None:
    store = LocalArtifactStore(tmp_path)
    service = RuleCheckService(engine=ConflictRuleEngine.from_file(), artifact_store=store)
    run_state = state_with_claims()
    run_state["coverage"]["user_tool_request"] = "rule_check"

    patch = await make_rule_check_node(service)(run_state)

    assert patch["coverage"]["user_tool_request"] is None
    assert patch["coverage"]["rule_check_conflicts"] >= 1
    report = await store.get_json(patch["coverage"]["rule_check_report_ref"])
    assert report["artifact_kind"] == "rule_check_report"
    assert len(report["report"]["evaluations"]) == 67


@pytest.mark.asyncio
async def test_property_check_node_aggregates_all_eight_rubrics(tmp_path) -> None:
    store = LocalArtifactStore(tmp_path)

    def make_node(property_id: str):
        async def node(state: RunState):
            return {
                "node_status": {"property_agent": NodeStatus.SUPPORTED},
                "coverage": {
                    "property_agent_trace": {
                        "property_id": state["coverage"]["property_id"],
                        "rubric_result": "CONDITIONAL",
                        "aggregation_summary": "Concept evidence only.",
                        "target_comparison": "Target frozen but not validated.",
                        "properties": [
                            {
                                "name": property_id,
                                "status": "assumption",
                                "rationale": "Detailed rationale from layer claims.",
                                "validation_items": ["Check with registered tool."],
                            }
                        ],
                        "missing_information": ["Deterministic evidence."],
                        "confidence": "LOW",
                    }
                },
            }

        return node

    nodes = {property_id: make_node(property_id) for property_id in PROPERTY_RUBRICS}
    service = PropertyCheckService(artifact_store=store, property_nodes=nodes)
    patch = await make_property_check_node(service)(state_with_claims())

    assert patch["node_status"]["property_check"] is NodeStatus.SUPPORTED
    assert patch["coverage"]["property_check_count"] == 8
    assert patch["coverage"]["property_check_summary"]["CONDITIONAL"] == 8
    report = await store.get_json(patch["coverage"]["property_check_report_ref"])
    assert report["artifact_kind"] == "property_check_report"
    assert len(report["report"]["records"]) == 8
    assert all(
        record["trace"]["properties"][0]["validation_items"]
        for record in report["report"]["records"]
    )
    assert report["report"]["records"][0]["evaluation_dimensions"]
