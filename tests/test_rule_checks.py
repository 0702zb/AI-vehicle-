from typing import Any

import pytest

from concept_platform.artifacts import LocalArtifactStore
from concept_platform.engineering_knowledge import PROPERTY_RUBRICS
from concept_platform.key_metrics import (
    coerce_scalar,
    key_metric_inputs_by_domain,
    metric_payload,
    metrics_by_domain,
)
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
    assert len(engine.rules) == 14

    outcome = engine.evaluate([])
    assert outcome.summary["UNKNOWN"] == 14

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
    assert "车身轴距 2900 mm 与底盘轴距 2800 mm 不一致" in wheelbase.reason
    assert wheelbase.reason_code == "rule_relation_violated"
    assert any(item.rule_id == "RULE-PKG-114" for item in outcome.conflicts)
    assert "rerun:chassis" in outcome.next_actions
    assert outcome.decision == "REGENERATE"


def test_pass_and_unknown_reasons_are_readable() -> None:
    engine = ConflictRuleEngine.from_file()
    claims = [
        claim("body", "body.wheelbase_mm", 2900),
        claim("chassis", "chassis.wheelbase_mm", 2900),
        claim("powertrain", "powertrain.hv_platform_v", 400),
        claim("ee", "ee.hv_platform_v", 800),
    ]
    outcome = engine.evaluate(claims)

    wheelbase = next(item for item in outcome.evaluations if item.rule_id == "RULE-PKG-114")
    assert wheelbase.decision == "PASS"
    assert wheelbase.title == "轴距一致性"
    assert "轴距一致" in wheelbase.reason
    assert wheelbase.reason_code == "rule_relation_holds"

    voltage = next(item for item in outcome.evaluations if item.rule_id == "RULE-PWR-402")
    assert voltage.decision == "FAIL"
    assert "电压平台不一致" in voltage.reason

    clearance = next(item for item in outcome.evaluations if item.rule_id == "RULE-PKG-102")
    assert clearance.decision == "UNKNOWN"
    assert "缺少输入" in clearance.reason
    assert "满载最小离地间隙" in clearance.reason
    assert "body.min_ground_clearance_mm_gvw" in clearance.missing_inputs


def test_class_defaults_resolve_for_band_rules() -> None:
    engine = ConflictRuleEngine.from_file()
    claims = [
        claim("body", "body.cd", 0.26),
        claim("cabin", "cabin.h30_mm", 300),
    ]
    outcome = engine.evaluate(claims)

    cd = next(item for item in outcome.evaluations if item.rule_id == "RULE-AERO-101")
    assert cd.decision == "PASS"
    assert "处于车型级别" in cd.reason

    h30 = next(item for item in outcome.evaluations if item.rule_id == "RULE-PKG-201")
    assert h30.decision == "PASS"
    assert "H30 300 mm 处于车型级别" in h30.reason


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
    assert len(report["report"]["evaluations"]) == 14
    assert report["report"]["summary"]["UNKNOWN"] == 0
    defaults = report["report"]["platform_default_inputs"]
    assert defaults
    assert "body.cd" in defaults
    assert "body.wheelbase_mm" not in defaults
    assert "chassis.wheelbase_mm" not in defaults
    conflict = next(
        item
        for item in report["report"]["conflicts"]
        if item["rule_id"] == "RULE-PKG-114"
    )
    assert conflict["claims"]["body.wheelbase_mm"]["value"] == 2900
    assert conflict["required_relation"]
    assert conflict["standard_ref"]
    wheelbase = next(
        item
        for item in report["report"]["evaluations"]
        if item["rule_id"] == "RULE-PKG-114"
    )
    assert wheelbase["title"] == "轴距一致性"
    assert "车身轴距 2900 mm 与底盘轴距 2800 mm 不一致" in wheelbase["reason"]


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
    assert len(report["report"]["evaluations"]) == 14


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


def test_key_metrics_and_rules_cover_each_other() -> None:
    mapping = key_metric_inputs_by_domain()

    assert "body.wheelbase_mm" in mapping["body"]
    assert "chassis.wheelbase_mm" in mapping["chassis"]
    assert "powertrain.energy_pack_bottom_clearance_mm_gvw" in mapping["powertrain"]
    assert "cabin.h30_mm" in mapping["cabin"]
    assert "adas.automation_level" in mapping["adas"]
    assert "ee.hv_platform_v" in mapping["ee"]

    declared = {name for names in mapping.values() for name in names}
    engine = ConflictRuleEngine.from_file()
    rule_inputs = {
        name
        for rule in engine.rules
        for name in rule.inputs
        if not name.startswith(("cls.", "premise."))
    }
    # No rule may reference a subject outside the KPI standard, and every KPI
    # must be checked by at least one rule: declaration and checking stay paired.
    assert rule_inputs <= declared
    assert declared <= rule_inputs


def test_rule_inputs_outside_key_metrics_are_rejected(tmp_path) -> None:
    rules = tmp_path / "rules.yaml"
    rules.write_text(
        "\n".join(
            [
                "version: '9.9'",
                "rules:",
                "  - id: RULE-BAD-001",
                "    category: C6_INTERFACE_GAP",
                "    severity: MINOR",
                "    domains: [body]",
                "    subject: rogue_metric",
                "    check:",
                "      expr: 'body.wheelbase_mm >= body.rogue_metric_mm'",
                "      inputs: [body.wheelbase_mm, body.rogue_metric_mm]",
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="outside the vehicle key metrics"):
        ConflictRuleEngine.from_file(rules)


def test_null_claim_value_counts_as_missing_input() -> None:
    outcome = ConflictRuleEngine.from_file().evaluate(
        [
            claim("powertrain", "powertrain.energy_pack_bottom_clearance_mm_gvw", None),
            claim("body", "body.min_ground_clearance_mm_gvw", 160),
        ]
    )
    evaluation = next(
        item for item in outcome.evaluations if item.rule_id == "RULE-PKG-102"
    )

    assert evaluation.decision == "UNKNOWN"
    assert "powertrain.energy_pack_bottom_clearance_mm_gvw" in evaluation.missing_inputs


def test_unknown_strings_never_pass_and_never_raise_type_errors() -> None:
    engine = ConflictRuleEngine.from_file()
    outcome = engine.evaluate(
        [
            claim("powertrain", "powertrain.energy_pack_bottom_clearance_mm_gvw", "UNKNOWN"),
            claim("body", "body.min_ground_clearance_mm_gvw", "未知"),
            claim("ee", "ee.adas_compute_tops", "UNKNOWN"),
            claim("adas", "adas.required_compute_tops", "UNKNOWN"),
        ]
    )

    clearance = next(item for item in outcome.evaluations if item.rule_id == "RULE-PKG-102")
    compute = next(item for item in outcome.evaluations if item.rule_id == "RULE-PWR-701")
    for evaluation in (clearance, compute):
        assert evaluation.decision == "UNKNOWN"
        assert evaluation.missing_inputs
        assert "rule_evaluation_error" not in evaluation.reason_code
    errors = [
        item for item in outcome.evaluations
        if item.reason_code.startswith("rule_evaluation_error")
    ]
    assert errors == []


def test_numeric_strings_are_compared_numerically() -> None:
    engine = ConflictRuleEngine.from_file()
    outcome = engine.evaluate(
        [
            claim("body", "body.wheelbase_mm", "2900"),
            claim("chassis", "chassis.wheelbase_mm", "2900 mm"),
            claim("powertrain", "powertrain.hv_platform_v", "400 V"),
            claim("ee", "ee.hv_platform_v", 400),
        ]
    )

    wheelbase = next(item for item in outcome.evaluations if item.rule_id == "RULE-PKG-114")
    voltage = next(item for item in outcome.evaluations if item.rule_id == "RULE-PWR-402")
    assert wheelbase.decision == "PASS"
    assert voltage.decision == "PASS"


def test_bool_strings_feed_redundancy_implication() -> None:
    engine = ConflictRuleEngine.from_file()
    outcome = engine.evaluate(
        [
            claim("adas", "adas.automation_level", "L3"),
            claim("chassis", "chassis.steering_redundancy_defined", "false"),
            claim("chassis", "chassis.braking_redundancy_defined", "false"),
            claim("ee", "ee.power_redundancy_defined", "否"),
        ]
    )

    redundancy = next(item for item in outcome.evaluations if item.rule_id == "RULE-INT-311")
    assert redundancy.decision == "FAIL"


def test_coerce_scalar_normalizes_model_values() -> None:
    assert coerce_scalar("2900") == 2900
    assert coerce_scalar("2900 mm") == 2900
    assert coerce_scalar("400 V") == 400
    assert coerce_scalar("15.5 kWh/100km") == 15.5
    assert coerce_scalar("true") is True
    assert coerce_scalar("否") is False
    assert coerce_scalar("L2+") == "L2+"
    assert coerce_scalar("2650-3050") == "2650-3050"
    for placeholder in ("UNKNOWN", "未知", "待定", "null", "", "  "):
        assert coerce_scalar(placeholder) is None


def test_metric_payload_marks_placeholders_undeclared() -> None:
    rows = metric_payload(
        {
            "body.wheelbase_mm": {"value": "2900"},
            "body.cd": {"value": "UNKNOWN"},
        }
    )
    by_subject = {row["subject"]: row for row in rows}

    assert by_subject["body.wheelbase_mm"]["declared"] is True
    assert by_subject["body.wheelbase_mm"]["value"] == 2900
    assert by_subject["body.wheelbase_mm"]["name"] == "轴距"
    assert by_subject["body.cd"]["declared"] is False
    assert by_subject["body.cd"]["value"] is None
    assert by_subject["body.cd"]["name"] == "风阻系数 Cd"


def test_platform_fallbacks_make_every_rule_decidable() -> None:
    metrics = [metric for group in metrics_by_domain().values() for metric in group]
    claims = [
        {
            "domain": metric.domain,
            "subject": metric.subject,
            "value": metric.fallback,
        }
        for metric in metrics
    ]

    outcome = ConflictRuleEngine.from_file().evaluate(claims)

    assert outcome.summary["UNKNOWN"] == 0
    assert outcome.summary["PASS"] == len(ConflictRuleEngine.from_file().rules)
