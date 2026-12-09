"""Unit contracts for the dependency-wave scheduler and the handoff ledger."""

from __future__ import annotations

from typing import Any

import pytest

from concept_platform.agents import AgentBackendValidationError
from concept_platform.assessment_schemas import LayerAssessment
from concept_platform.engineering_knowledge import DOMAIN_SUBMITTABLE_PROPERTY_IDS
from concept_platform.layer_agents import (
    HANDOFF_DEPS,
    MAX_HANDOFF_CLAIMS,
    build_handoff,
    build_status_handoff,
    handed_over_claims,
    plan_tool_waves,
    validate_handoff_refs,
    validate_submittable_property_ids,
)
from concept_platform.state import NodeStatus

MANIFEST = "sha256:handoff-manifest"


def assessment(
    domain: str,
    claims: list[dict[str, Any]] | None = None,
    property_ids: tuple[str, ...] = ("package_space",),
) -> LayerAssessment:
    return LayerAssessment.model_validate(
        {
            "project_id": "project-a",
            "concept_id": "concept-handoff",
            "concept_version": "brief-v1",
            "context_manifest_hash": MANIFEST,
            "status": "assumption",
            "summary": f"{domain} architecture report.",
            "layer_id": domain,
            "property_impacts": [
                {
                    "property_id": property_id,
                    "description": f"{domain} {property_id} impact.",
                    "engineering_implications": "Needs deterministic verification.",
                }
                for property_id in property_ids
            ],
            "claims": claims
            if claims is not None
            else [
                {
                    "subject": f"{domain}.wheelbase_mm",
                    "value": 2900,
                    "unit": "mm",
                    "statement": f"{domain} wheelbase is an assumption.",
                }
            ],
            "overall_assessment": "FEASIBLE_WITH_CONDITIONS",
        }
    )


def claim(subject: str, value: Any) -> dict[str, Any]:
    return {"subject": subject, "value": value, "statement": f"{subject} is stated."}


def test_waves_respect_every_declared_dependency() -> None:
    waves = plan_tool_waves(("body", "powertrain", "cabin", "chassis", "adas", "ee"))
    assert waves == (("body", "ee"), ("cabin",), ("powertrain",), ("chassis",), ("adas",))
    position = {name: index for index, wave in enumerate(waves) for name in wave}
    for domain, upstreams in HANDOFF_DEPS.items():
        for upstream in upstreams:
            assert position[upstream] < position[domain]


def test_waves_project_away_upstreams_that_were_not_selected() -> None:
    assert plan_tool_waves(("chassis",)) == (("chassis",),)
    # adas only waits for upstreams this run actually calls; an unselected
    # chassis cannot hand anything over, so adas must not deadlock behind it.
    assert plan_tool_waves(("adas", "body")) == (("adas", "body"),)
    assert plan_tool_waves(("adas", "chassis")) == (("chassis",), ("adas",))


def test_unknown_tools_stay_in_the_first_wave() -> None:
    assert plan_tool_waves(("mystery", "body")) == (("mystery", "body"),)


def test_handoff_skips_summary_and_caps_claims() -> None:
    many = [claim(f"body.k{index}", index) for index in range(MAX_HANDOFF_CLAIMS + 3)]
    handoff = build_handoff("body", assessment("body", many))
    assert "summary" not in handoff
    assert len(handoff["claims"]) == MAX_HANDOFF_CLAIMS
    assert handoff["claims_truncated"] == 3
    assert handoff["status"] == "assumption"


def test_blocked_upstream_hands_over_status_only() -> None:
    handoff = build_status_handoff("body", NodeStatus.BLOCKED)
    assert handoff["claims"] == []
    assert handoff["status"] == "blocked"
    assert handoff["from_domain"] == "body"


def test_relayed_upstream_claims_are_not_recitable() -> None:
    handoff = build_handoff(
        "chassis",
        assessment(
            "chassis",
            [claim("upstream:body.wheelbase_mm", 2900), claim("chassis.track_mm", 1600)],
        ),
    )
    table = handed_over_claims([handoff])
    assert set(table) == {"upstream:chassis.track_mm"}


def test_valid_upstream_citation_passes() -> None:
    upstream = build_handoff("body", assessment("body"))
    allowed = handed_over_claims([upstream])
    proposal = assessment(
        "chassis",
        [
            claim("upstream:body.wheelbase_mm", 2900.0),
            claim("chassis.wheelbase_mm", 2900),
        ],
    )
    validate_handoff_refs(proposal, domain="chassis", allowed=allowed)


def test_fabricated_upstream_citation_is_rejected() -> None:
    with pytest.raises(AgentBackendValidationError, match="absent from this round"):
        validate_handoff_refs(
            assessment("chassis", [claim("upstream:body.wheelbase_mm", 2900)]),
            domain="chassis",
            allowed={},
        )


def test_rewritten_upstream_value_is_rejected() -> None:
    allowed = handed_over_claims([build_handoff("body", assessment("body"))])
    with pytest.raises(AgentBackendValidationError, match="different number"):
        validate_handoff_refs(
            assessment("chassis", [claim("upstream:body.wheelbase_mm", 2800)]),
            domain="chassis",
            allowed=allowed,
        )


def test_foreign_domain_subject_is_rejected() -> None:
    with pytest.raises(AgentBackendValidationError, match="another domain"):
        validate_handoff_refs(
            assessment("chassis", [claim("body.wheelbase_mm", 2900)]),
            domain="chassis",
            allowed={},
        )


# --- cost amounts across the boundary -----------------------------------------
#
# PropertyImpact is defined as "a downstream handoff record", yet the handoff used
# to drop delta_value/delta_basis. A consumer then saw property_id="cost_mek" with
# no amount and could only re-derive it from prose -- exactly the quoting the
# summary exclusion exists to prevent.


def cost_assessment(
    domain: str,
    delta_value: float | None,
    delta_basis: str | None,
) -> LayerAssessment:
    return LayerAssessment.model_validate(
        {
            "project_id": "project-a",
            "concept_id": "concept-handoff",
            "concept_version": "brief-v1",
            "context_manifest_hash": MANIFEST,
            "status": "assumption",
            "summary": f"{domain} architecture report.",
            "layer_id": domain,
            "property_impacts": [
                {
                    "property_id": "cost_mek",
                    "description": f"{domain} cost impact.",
                    "engineering_implications": "Needs BOM confirmation.",
                    "delta_value": delta_value,
                    "delta_unit": "CNY" if delta_value is not None else None,
                    "delta_basis": delta_basis,
                }
            ],
            "claims": [claim(f"{domain}.cost_cny", delta_value or 0)],
            "overall_assessment": "FEASIBLE_WITH_CONDITIONS",
        }
    )


def test_a_priced_impact_keeps_its_amount_and_basis() -> None:
    handoff = build_handoff("powertrain", cost_assessment("powertrain", 1250.0, "per_vehicle"))
    (impact,) = handoff["property_impacts"]
    assert impact["property_id"] == "cost_mek"
    assert impact["delta_value"] == 1250.0
    assert impact["delta_unit"] == "CNY"
    assert impact["delta_basis"] == "per_vehicle"
    assert impact["reuse_declaration"] is None


def test_an_unpriced_impact_stays_absent_rather_than_zero() -> None:
    handoff = build_handoff("powertrain", cost_assessment("powertrain", None, None))
    (impact,) = handoff["property_impacts"]
    assert impact["delta_value"] is None
    assert impact["delta_unit"] is None
    assert impact["delta_basis"] is None


def test_a_one_off_investment_keeps_its_own_basis() -> None:
    """per_vehicle and one_off must stay distinguishable; the handoff carries the label."""

    priced = build_handoff("body", cost_assessment("body", 2400.0, "per_vehicle"))
    spend = build_handoff("body", cost_assessment("body", 2400.0, "one_off"))
    assert priced["property_impacts"][0]["delta_value"] == spend["property_impacts"][0]["delta_value"]
    assert priced["property_impacts"][0]["delta_basis"] != spend["property_impacts"][0]["delta_basis"]


# --- submittable property ids -------------------------------------------------
#
# The prompt lists the ids a domain may declare; nothing enforced the list until
# validate_submittable_property_ids. A model answering `bom_cost` instead of
# `cost_mek` produced a structurally valid proposal, the handoff check had nothing
# to say, and the cost projection silently dropped the row -- the approval screen
# then read "no domain submitted cost this run" with every test green.


def test_a_property_id_outside_the_whitelist_is_rejected() -> None:
    with pytest.raises(AgentBackendValidationError) as exc:
        validate_submittable_property_ids(
            assessment("body", property_ids=("mass", "bom_cost")), domain="body"
        )

    message = str(exc.value)
    assert "bom_cost" in message
    assert "allowed: " + ", ".join(DOMAIN_SUBMITTABLE_PROPERTY_IDS) in message


def test_the_rejection_message_quotes_the_shared_tuple_not_a_literal() -> None:
    """The allowed set is derived, so it cannot drift away from the rubric table."""

    with pytest.raises(AgentBackendValidationError) as exc:
        validate_submittable_property_ids(
            assessment("body", property_ids=("bom_cost",)), domain="body"
        )

    quoted = str(exc.value).split("allowed: ", 1)[1]
    assert quoted == ", ".join(DOMAIN_SUBMITTABLE_PROPERTY_IDS)


def test_every_submittable_id_passes_in_one_proposal() -> None:
    """No false rejection: the whole whitelist in a single assessment is accepted."""

    validate_submittable_property_ids(
        assessment("body", property_ids=DOMAIN_SUBMITTABLE_PROPERTY_IDS), domain="body"
    )


def test_the_whitelist_equals_the_rubric_table_on_this_runtime() -> None:
    """Documents a deliberate semantic difference from the subgraph branch.

    There, four ids were submittable and the other four rubrics were platform-level
    findings a single domain could not hand over, so `investment` was refused even
    though it had a rubric. Here the layer agent runs one flat set of eight domain
    tools and its prompt lists all eight, so a narrower tuple would reject ids the
    prompt itself demands. If someone narrows the tuple without changing the prompt,
    this test is the first thing that fails.
    """

    from concept_platform.engineering_knowledge import PROPERTY_RUBRICS

    assert set(DOMAIN_SUBMITTABLE_PROPERTY_IDS) == set(PROPERTY_RUBRICS)
    # The specific id that flipped, spelled out so the diff is readable.
    validate_submittable_property_ids(
        assessment("body", property_ids=("investment",)), domain="body"
    )
