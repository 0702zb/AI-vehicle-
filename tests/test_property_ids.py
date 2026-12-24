"""The property-id tables must agree with each other, not merely look right.

``cost_mek`` used to be written out in six places: the rubric table (twice, as key
and as argument), the domain prompt whitelist, two sets of prompt prose and the
cost projection filter. Renaming it in all but one place raised nothing: the
rubric still registered, the prompts still parsed and the approval screen quietly
reported "no domain submitted cost this run". These tests pin the three
relationships that no prose assertion can see.
"""

from concept_platform import presentation
from concept_platform.engineering_knowledge import (
    DOMAIN_SUBMITTABLE_PROPERTY_IDS,
    PROPERTY_COST_MEK,
    PROPERTY_RUBRICS,
    PropertyVerdictStatus,
)
from concept_platform.layer_agents import domain_tool_system_instruction


def test_submittable_property_ids_all_have_rubrics() -> None:
    unknown = set(DOMAIN_SUBMITTABLE_PROPERTY_IDS) - set(PROPERTY_RUBRICS)
    assert not unknown, f"prompts allow property ids with no rubric: {sorted(unknown)}"


def test_rubrics_are_keyed_by_their_own_property_id() -> None:
    mismatched = {
        key: rubric.property_id
        for key, rubric in PROPERTY_RUBRICS.items()
        if key != rubric.property_id
    }
    assert not mismatched, f"rubric key and property_id disagree: {mismatched}"


def test_cost_projection_targets_a_registered_rubric() -> None:
    assert presentation._COST_PROPERTY_ID == PROPERTY_COST_MEK
    assert presentation._COST_PROPERTY_ID in PROPERTY_RUBRICS


def test_domain_prompt_whitelist_is_derived_from_the_tuple() -> None:
    """The whitelist sentence is generated, so both sides move together."""

    instruction = domain_tool_system_instruction("body")

    assert "、".join(DOMAIN_SUBMITTABLE_PROPERTY_IDS) in instruction
    for property_id in DOMAIN_SUBMITTABLE_PROPERTY_IDS:
        assert property_id in instruction
    # A property id that has a rubric but is not a domain deliverable must not leak
    # into the whitelist through a stray literal.
    not_submittable = set(PROPERTY_RUBRICS) - set(DOMAIN_SUBMITTABLE_PROPERTY_IDS)
    whitelist_line = instruction.rsplit("只能使用", 1)[-1]
    for property_id in not_submittable:
        assert property_id not in whitelist_line


def test_domain_prompt_states_what_the_backend_will_do() -> None:
    """The list is a request unless the prompt names the enforcement behind it.

    ``validate_submittable_property_ids`` blocks the whole domain on an unknown id.
    A prompt that only lists ids reads as advice, and a model that ignores advice
    costs the run a domain without ever knowing why.
    """

    instruction = domain_tool_system_instruction("body")
    assert "会被后端拒绝" in instruction
    assert "blocked" in instruction


def test_every_rubric_speaks_the_verdict_language_the_agent_validates() -> None:
    """``rubric_result`` is a PropertyVerdictStatus; a rule naming anything else is unparseable.

    ``cost_mek`` once described its verdicts in ProposalStatus words
    (supported/assumption/unknown/blocked). The property agent validates
    rubric_result against PropertyVerdictStatus, so a model that followed the
    rubric would have returned a value the schema rejects.
    """

    allowed = {member.value for member in PropertyVerdictStatus}
    stray = {
        (key, rule.split(":", 1)[0].strip())
        for key, rubric in PROPERTY_RUBRICS.items()
        for rule in rubric.decision_rules
        if rule.split(":", 1)[0].strip() not in allowed
    }
    assert not stray, f"rubric rules use verdicts the agent schema rejects: {sorted(stray)}"


def test_cost_rubric_never_asks_for_a_compliance_fail() -> None:
    """No MEK target exists, so a FAIL line would invite a verdict the platform cannot ground."""

    rules = PROPERTY_RUBRICS[PROPERTY_COST_MEK].decision_rules
    assert any(rule.startswith("INSUFFICIENT_INFORMATION:") for rule in rules)
    fail_rule = next(rule for rule in rules if rule.startswith("FAIL:"))
    assert "not issued" in fail_rule.lower()
