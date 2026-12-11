from concept_platform.assessment_schemas import LayerAssessment
from concept_platform.engineering_knowledge import DOMAIN_PACKS
from concept_platform.layer_agents import (
    LAYER_ROUTER_SYSTEM_INSTRUCTION,
    SHARED_RULES,
    ToolAgentInput,
    filter_key_metric_claims,
    missing_key_metrics,
    render_key_metric_contract,
    undetermined_key_metrics,
)
from concept_platform.prompts import (
    LAYER_REQUIRED_OUTPUT_RULE,
    LAYER_SHARED_SYSTEM_PROMPT,
    PROPERTY_REQUIRED_OUTPUT_RULE,
    SCOPE_ENVELOPE_RULE,
    render_domain_pack,
)
from concept_platform.property_agent import SYSTEM_INSTRUCTION as PROPERTY_SYSTEM_INSTRUCTION


def test_layer_prompts_require_verbatim_scope_echo() -> None:
    assert SCOPE_ENVELOPE_RULE in LAYER_SHARED_SYSTEM_PROMPT
    assert SCOPE_ENVELOPE_RULE in LAYER_ROUTER_SYSTEM_INSTRUCTION
    assert SCOPE_ENVELOPE_RULE in PROPERTY_SYSTEM_INSTRUCTION
    for field in ("project_id", "concept_id", "concept_version", "context_manifest_hash"):
        assert field in SCOPE_ENVELOPE_RULE


def test_required_output_rules_are_injected() -> None:
    assert LAYER_REQUIRED_OUTPUT_RULE in LAYER_SHARED_SYSTEM_PROMPT
    assert PROPERTY_REQUIRED_OUTPUT_RULE in PROPERTY_SYSTEM_INSTRUCTION
    for field in (
        "project_id",
        "status",
        "layer_id",
        "summary",
        "property_impacts",
        "overall_assessment",
    ):
        assert field in LAYER_REQUIRED_OUTPUT_RULE
    assert "Do not evaluate other domains" in LAYER_REQUIRED_OUTPUT_RULE
    assert "upstream_handoffs" in LAYER_REQUIRED_OUTPUT_RULE
    assert "upstream:<upstream subject>" in LAYER_REQUIRED_OUTPUT_RULE
    assert "never write UNKNOWN" in LAYER_REQUIRED_OUTPUT_RULE
    assert "best concept-stage estimate" in LAYER_REQUIRED_OUTPUT_RULE
    assert "不得用 UNKNOWN" in SHARED_RULES
    assert "architecture report" in LAYER_SHARED_SYSTEM_PROMPT
    for field in ("aggregation_summary", "target_comparison", "rationale", "missing_information"):
        assert field in PROPERTY_REQUIRED_OUTPUT_RULE


def test_key_metric_contract_names_exact_subjects_per_domain() -> None:
    body = render_key_metric_contract("body")
    assert "整车关键指标契约" in body
    assert "只声明以下 5 项" in body
    assert "body.wheelbase_mm（轴距，mm 数值" in body
    assert "body.cd（风阻系数 Cd，数值" in body
    assert "chassis.wheelbase_mm" not in body

    chassis = render_key_metric_contract("chassis")
    assert "只声明以下 4 项" in chassis
    assert "chassis.wheelbase_mm" in chassis
    assert "chassis.steering_redundancy_defined（转向冗余已声明，布尔 true/false" in chassis
    assert "body.wheelbase_mm" not in chassis

    adas = render_key_metric_contract("adas")
    assert "adas.automation_level（自动驾驶等级，等级文本（L2/L2+/L3）" in adas
    assert "claims.subject 必须逐字使用以上主体名" in adas
    assert "evidence_class=ASSUMED" in adas
    assert "禁止把 value 写成 UNKNOWN" in adas
    assert "平台会丢弃" in adas


def test_missing_key_metrics_requires_verbatim_subjects() -> None:
    required = ("body.wheelbase_mm", "body.cd")
    assert missing_key_metrics("body", ["wheelbase_mm"], required) == ("body.cd",)
    assert missing_key_metrics(
        "body", ["body.wheelbase_mm", "cd"], required
    ) == ()
    assert missing_key_metrics("body", ["wheelbase_range"], required) == required


def test_filter_key_metric_claims_drops_extras_and_keeps_upstream() -> None:
    proposal = LayerAssessment(
        project_id="p",
        concept_id="c",
        concept_version="v",
        context_manifest_hash="h",
        status="assumption",
        summary="body report",
        assumptions=["a"],
        risks=["r"],
        questions=[],
        layer_id="body",
        property_impacts=[
            {
                "property_id": "package_space",
                "description": "one impact",
                "engineering_implications": "verify",
            }
        ],
        claims=[
            {"subject": "body.wheelbase_mm", "value": 2900, "statement": "s1"},
            {"subject": "cd", "value": 0.30, "statement": "s2"},
            {"subject": "body.w3_mm", "value": 1600, "statement": "s3"},
            {"subject": "upstream:ee.hv_platform_v", "value": 400, "statement": "s4"},
        ],
        overall_assessment="FEASIBLE",
    )
    filtered, dropped = filter_key_metric_claims(
        proposal, domain="body", required=("body.wheelbase_mm", "body.cd")
    )

    subjects = [claim.subject for claim in filtered.claims]
    assert "body.wheelbase_mm" in subjects
    assert "body.cd" in subjects
    assert "upstream:ee.hv_platform_v" in subjects
    assert "body.w3_mm" not in subjects
    assert dropped == ("body.w3_mm",)


def test_undetermined_key_metrics_flags_absent_and_placeholder_values() -> None:
    proposal = LayerAssessment(
        project_id="p",
        concept_id="c",
        concept_version="v",
        context_manifest_hash="h",
        status="assumption",
        summary="body report",
        assumptions=["a"],
        risks=["r"],
        questions=[],
        layer_id="body",
        property_impacts=[
            {
                "property_id": "package_space",
                "description": "one impact",
                "engineering_implications": "verify",
            }
        ],
        claims=[
            {"subject": "body.wheelbase_mm", "value": 2900, "statement": "s1"},
            {"subject": "cd", "value": "UNKNOWN", "statement": "s2"},
            {"subject": "body.overall_height_mm", "value": None, "statement": "s3"},
        ],
        overall_assessment="FEASIBLE",
    )
    required = (
        "body.wheelbase_mm",
        "body.cd",
        "body.overall_height_mm",
        "body.overall_width_mm",
    )

    assert undetermined_key_metrics("body", proposal.claims, required) == (
        "body.cd",
        "body.overall_height_mm",
        "body.overall_width_mm",
    )


def test_tool_agent_input_carries_required_and_missing_claims() -> None:
    payload = ToolAgentInput(
        concept="c", required_claims=["body.wheelbase_mm"], missing_claims=["body.cd"]
    )
    assert payload.required_claims == ["body.wheelbase_mm"]
    assert payload.missing_claims == ["body.cd"]


def test_cost_increment_requirement_is_locked_in_both_prompts() -> None:
    """Removing this silently would make every cost row read "未提供" for no reason."""

    for rule in (LAYER_REQUIRED_OUTPUT_RULE, SHARED_RULES):
        assert "cost_mek" in rule
        for field in ("delta_value", "delta_unit", "delta_basis"):
            assert field in rule
        # One currency only: the projection sums CNY and cannot convert anything else.
        assert "CNY" in rule


def test_domain_prompt_sections_have_no_cross_domain_content() -> None:
    for domain in ("body", "chassis", "powertrain"):
        text = render_domain_pack(DOMAIN_PACKS[domain])
        for key in ("critical_interfaces", "expected_handoff", "assessment_dimensions"):
            assert key not in text
        for other in ("Chassis:", "Body:", "Powertrain:", "Cabin:", "E/E:"):
            assert other not in text
    assert "其它领域" in SHARED_RULES
