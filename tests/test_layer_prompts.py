from concept_platform.engineering_knowledge import DOMAIN_PACKS
from concept_platform.layer_agents import (
    LAYER_ROUTER_SYSTEM_INSTRUCTION,
    SHARED_RULES,
    ToolAgentInput,
    missing_rule_inputs,
    render_rule_input_contract,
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
    assert "architecture report" in LAYER_SHARED_SYSTEM_PROMPT
    for field in ("aggregation_summary", "target_comparison", "rationale", "missing_information"):
        assert field in PROPERTY_REQUIRED_OUTPUT_RULE


def test_rule_input_contract_names_exact_subjects_per_domain() -> None:
    body = render_rule_input_contract("body")
    assert "规则校核输入契约" in body
    assert "body.wheelbase_mm（mm 数值）" in body
    assert "body.underbody_length_mm" in body
    assert "chassis.wheelbase_mm" not in body

    chassis = render_rule_input_contract("chassis")
    assert "chassis.wheelbase_mm" in chassis
    assert "chassis.steering_redundancy_defined（布尔 true/false）" in chassis

    adas = render_rule_input_contract("adas")
    assert "adas.automation_level（文本等级（如 L2/L3））" in adas
    assert "claims.subject 必须逐字使用以上主体名" in adas
    assert "evidence_class=ASSUMED" in adas


def test_missing_rule_inputs_requires_verbatim_subjects() -> None:
    required = ("body.wheelbase_mm", "body.underbody_length_mm")
    assert missing_rule_inputs("body", ["wheelbase_mm"], required) == (
        "body.underbody_length_mm",
    )
    assert missing_rule_inputs(
        "body", ["body.wheelbase_mm", "underbody_length_mm"], required
    ) == ()
    assert missing_rule_inputs("body", ["wheelbase_range"], required) == required


def test_tool_agent_input_carries_required_and_missing_claims() -> None:
    payload = ToolAgentInput(
        concept="c", required_claims=["body.wheelbase_mm"], missing_claims=["body.cd"]
    )
    assert payload.required_claims == ["body.wheelbase_mm"]
    assert payload.missing_claims == ["body.cd"]


def test_domain_prompt_sections_have_no_cross_domain_content() -> None:
    for domain in ("body", "chassis", "powertrain"):
        text = render_domain_pack(DOMAIN_PACKS[domain])
        for key in ("critical_interfaces", "expected_handoff", "assessment_dimensions"):
            assert key not in text
        for other in ("Chassis:", "Body:", "Powertrain:", "Cabin:", "E/E:"):
            assert other not in text
    assert "其它领域" in SHARED_RULES
