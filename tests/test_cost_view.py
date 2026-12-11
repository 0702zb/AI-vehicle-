"""The cost view must keep three cases apart: priced, submitted-but-unpriced, absent.

The whole point of the projection is that a domain without a cost basis looks
different from a domain that reported zero. Collapsing them would let an
incomplete total read as a complete one at the approval gate.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from concept_platform.assessment_schemas import PropertyImpact
from concept_platform.presentation import build_cost_view, build_user_summary, render_summary_text


def _impact(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "property_id": "cost_mek",
        "description": "电池包容量提升带来成本增量。",
        "engineering_implications": "需要采购确认电芯单价。",
        "evidence_class": "ASSUMED",
        "confidence": "LOW",
        "source_ids": [],
    }
    base.update(overrides)
    return base


def _assessment(domain: str, impacts: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "layer_id": domain,
        "status": "supported",
        "summary": f"{domain} 架构报告",
        "property_impacts": impacts,
        "claims": [],
        "overall_assessment": "FEASIBLE",
    }


def _state(assessments: dict[str, Any]) -> dict[str, Any]:
    return {"node_status": {}, "coverage": {"layer_agent_assessments": assessments}}


def test_priced_impact_is_projected_with_value_and_evidence() -> None:
    state = _state(
        {
            "body": _assessment(
                "body",
                [
                    _impact(
                        delta_value=150.0,
                        delta_unit="CNY",
                        delta_basis="per_vehicle",
                        evidence_class="VERIFIED",
                        confidence="MEDIUM",
                        source_ids=["cost_lib:v3#part-4471"],
                    )
                ],
            )
        }
    )

    view = build_cost_view(state)
    row = view["domains"][0]

    assert row["domain"] == "body"
    assert row["submitted"] is True
    assert row["priced"] is True
    assert row["delta_value"] == 150.0
    assert row["delta_unit"] == "CNY"
    assert row["delta_basis"] == "per_vehicle"
    assert row["evidence_class"] == "VERIFIED"
    assert row["source_ids"] == ["cost_lib:v3#part-4471"]
    assert view["priced_domains"] == ["body"]
    assert view["missing_domains"] == []
    assert view["unpriced_domains"] == []
    assert view["partial_total"] == 150.0
    assert view["total_is_partial"] is False


def test_null_delta_is_unpriced_and_never_counts_as_zero() -> None:
    state = _state(
        {
            "body": _assessment(
                "body",
                [
                    _impact(
                        delta_value=None,
                        delta_unit=None,
                        delta_basis=None,
                        evidence_class="UNKNOWN",
                        engineering_implications="缺电芯单价与模具摊销口径。",
                    )
                ],
            )
        }
    )

    view = build_cost_view(state)
    row = view["domains"][0]

    assert row["submitted"] is True
    assert row["priced"] is False
    assert row["delta_value"] is None
    assert row["engineering_implications"] == "缺电芯单价与模具摊销口径。"
    assert view["unpriced_domains"] == ["body"]
    assert view["priced_domains"] == []
    # Nothing was priced, so there is no total to read as zero.
    assert view["partial_total"] == 0.0
    assert view["total_is_partial"] is True


def test_domain_without_cost_impact_is_missing_not_zero() -> None:
    state = _state(
        {
            "body": _assessment(
                "body",
                [_impact(delta_value=150.0, delta_unit="CNY", delta_basis="per_vehicle")],
            ),
            "chassis": _assessment(
                "chassis",
                [
                    _impact(
                        property_id="mass",
                        description="簧下质量增加。",
                        engineering_implications="需要轻量化复核。",
                    )
                ],
            ),
        }
    )

    view = build_cost_view(state)

    assert view["domain_count"] == 2
    assert view["missing_domains"] == ["chassis"]
    assert [row["submitted"] for row in view["domains"]] == [True, False]
    assert view["partial_total"] == 150.0
    # One domain never reported cost, so the total is not the vehicle total.
    assert view["total_is_partial"] is True


def test_totals_never_mix_one_off_with_per_vehicle() -> None:
    state = _state(
        {
            "body": _assessment(
                "body",
                [_impact(delta_value=150.0, delta_unit="CNY", delta_basis="per_vehicle")],
            ),
            "cockpit": _assessment(
                "cockpit",
                [_impact(delta_value=9000.0, delta_unit="CNY", delta_basis="one_off")],
            ),
        }
    )

    view = build_cost_view(state)

    assert view["partial_total"] == 150.0
    assert view["partial_total_basis"] == "per_vehicle"
    # Both domains are priced, but only one is additive at this basis.
    assert view["priced_domains"] == ["body", "cockpit"]
    assert view["total_is_partial"] is True


def test_totals_never_mix_currencies() -> None:
    state = _state(
        {
            "body": _assessment(
                "body",
                [_impact(delta_value=150.0, delta_unit="CNY", delta_basis="per_vehicle")],
            ),
            "cockpit": _assessment(
                "cockpit",
                [_impact(delta_value=40.0, delta_unit="EUR", delta_basis="per_vehicle")],
            ),
        }
    )

    view = build_cost_view(state)

    assert view["partial_total"] == 150.0
    assert view["partial_total_unit"] == "CNY"
    assert view["total_is_partial"] is True


def test_string_and_bool_deltas_are_not_treated_as_amounts() -> None:
    state = _state(
        {
            "body": _assessment(
                "body",
                [
                    _impact(
                        delta_value="约 150 CNY",
                        delta_unit="CNY",
                        delta_basis="per_vehicle",
                    )
                ],
            ),
            "cockpit": _assessment(
                "cockpit",
                [_impact(delta_value=True, delta_unit="CNY", delta_basis="per_vehicle")],
            ),
        }
    )

    view = build_cost_view(state)

    assert view["priced_domains"] == []
    assert view["partial_total"] == 0.0


def test_empty_state_yields_empty_view() -> None:
    view = build_cost_view({"coverage": {}})

    assert view["domains"] == []
    assert view["domain_count"] == 0
    assert view["missing_domains"] == []
    assert view["partial_total"] == 0.0
    assert view["total_is_partial"] is False


def test_view_falls_back_to_the_layer_trace() -> None:
    """Older traces nest the assessment inside tool_results; both shapes must read."""

    state = {
        "coverage": {
            "layer_agent_trace": {
                "tool_results": {
                    "body": {
                        "summary": "车身报告",
                        "assessment": _assessment(
                            "body",
                            [
                                _impact(
                                    delta_value=150.0,
                                    delta_unit="CNY",
                                    delta_basis="per_vehicle",
                                )
                            ],
                        ),
                    }
                }
            }
        }
    }

    view = build_cost_view(state)

    assert [row["domain"] for row in view["domains"]] == ["body"]
    assert view["partial_total"] == 150.0


def test_summary_carries_the_cost_view() -> None:
    state = _state(
        {
            "body": _assessment(
                "body",
                [_impact(delta_value=150.0, delta_unit="CNY", delta_basis="per_vehicle")],
            )
        }
    )

    summary = build_user_summary(state)

    assert summary["cost"]["partial_total"] == 150.0


def test_render_summary_text_shows_cost_gaps() -> None:
    state = _state(
        {
            "body": _assessment(
                "body",
                [
                    _impact(
                        delta_value=150.0,
                        delta_unit="CNY",
                        delta_basis="per_vehicle",
                        evidence_class="VERIFIED",
                    )
                ],
            ),
            "cockpit": _assessment(
                "cockpit", [_impact(delta_value=None, evidence_class="UNKNOWN")]
            ),
            "chassis": _assessment("chassis", []),
        }
    )

    text = render_summary_text(build_user_summary(state))

    assert "成本" in text
    assert "body" in text
    # Both non-priced shapes must be distinguishable from a priced zero.
    assert "未量化" in text
    assert "未提供" in text
    assert len(text.splitlines()) <= 26


def test_render_summary_text_omits_cost_section_without_data() -> None:
    """No cost data must not print a cost section that reads as evaluated."""

    text = render_summary_text(build_user_summary({"coverage": {}}))

    assert "成本" not in text


def test_property_impact_accepts_cost_fields_and_defaults_to_none() -> None:
    impact = PropertyImpact(
        property_id="cost_mek",
        description="电池包增量成本。",
        engineering_implications="待采购确认。",
    )

    assert impact.delta_value is None
    assert impact.delta_unit is None
    assert impact.delta_basis is None
    assert impact.reuse_declaration is None


def test_property_impact_keeps_cost_payload() -> None:
    impact = PropertyImpact(
        property_id="cost_mek",
        description="电池包增量成本。",
        engineering_implications="待采购确认。",
        evidence_class="ASSUMED",
        delta_value=80.0,
        delta_unit="CNY",
        delta_basis="per_vehicle",
        reuse_declaration="门板沿用上一代模具。",
    )

    assert impact.delta_value == 80.0
    assert impact.delta_basis == "per_vehicle"
    assert impact.reuse_declaration == "门板沿用上一代模具。"


def test_property_impact_rejects_a_misspelled_cost_field() -> None:
    """extra=forbid must stay on: a typo would otherwise drop the amount silently."""

    with pytest.raises(ValidationError):
        PropertyImpact(
            property_id="cost_mek",
            description="电池包增量成本。",
            engineering_implications="待采购确认。",
            delta=80.0,
        )


def test_basis_spellings_are_normalised_before_additivity() -> None:
    """A hyphen must not silently drop an amount out of the total."""

    for spelling in ("per-vehicle", "PER VEHICLE", "Per_Vehicle"):
        state = _state(
            {
                "body": _assessment(
                    "body",
                    [_impact(delta_value=150.0, delta_unit="CNY", delta_basis=spelling)],
                )
            }
        )

        view = build_cost_view(state)
        row = view["domains"][0]

        assert row["delta_basis"] == "per_vehicle", spelling
        assert row["delta_basis_raw"] == spelling
        assert view["partial_total"] == 150.0, spelling
        assert view["total_is_partial"] is False, spelling


def test_parts_with_the_same_basis_are_summed() -> None:
    state = _state(
        {
            "body": _assessment(
                "body",
                [
                    _impact(delta_value=150.0, delta_unit="CNY", delta_basis="per_vehicle"),
                    _impact(delta_value=50.0, delta_unit="CNY", delta_basis="per_vehicle"),
                ],
            )
        }
    )

    view = build_cost_view(state)
    row = view["domains"][0]

    assert row["delta_value"] == 200.0
    assert row["mixed"] is False
    assert row["impact_count"] == 2
    assert view["partial_total"] == 200.0


def test_parts_with_a_different_basis_are_flagged_not_dropped() -> None:
    state = _state(
        {
            "body": _assessment(
                "body",
                [
                    _impact(delta_value=150.0, delta_unit="CNY", delta_basis="per_vehicle"),
                    _impact(delta_value=9000.0, delta_unit="CNY", delta_basis="one_off"),
                ],
            )
        }
    )

    view = build_cost_view(state)
    row = view["domains"][0]

    assert row["delta_value"] == 150.0
    assert row["mixed"] is True
    assert row["impact_count"] == 2


def test_render_names_the_denominator_of_a_one_off_amount() -> None:
    state = _state(
        {
            "cockpit": _assessment(
                "cockpit",
                [
                    _impact(
                        delta_value=9000.0,
                        delta_unit="CNY",
                        delta_basis="one_off",
                        evidence_class="VERIFIED",
                    )
                ],
            )
        }
    )

    text = render_summary_text(build_user_summary(state))

    # A mould cost is not a per-vehicle cost.
    assert "+9000 CNY/一次性" in text
    assert "CNY/车" not in text


def test_amount_without_a_unit_is_never_totaled() -> None:
    """Two unit-less amounts do not share a denominator either."""

    state = _state(
        {
            "body": _assessment(
                "body",
                [_impact(delta_value=150.0, delta_unit=None, delta_basis="per_vehicle")],
            ),
            "chassis": _assessment(
                "chassis",
                [_impact(delta_value=60.0, delta_unit=None, delta_basis="per_vehicle")],
            ),
        }
    )

    view = build_cost_view(state)

    assert view["priced_domains"] == ["body", "chassis"]
    assert view["partial_total"] == 0.0
    assert view["partial_total_basis"] == ""
    assert view["total_is_partial"] is True


def test_no_total_is_printed_when_nothing_is_per_vehicle() -> None:
    """A total of 0 would read as "adds no cost", not "no additive basis"."""

    state = _state(
        {
            "body": _assessment(
                "body", [_impact(delta_value=9000.0, delta_unit="CNY", delta_basis="one_off")]
            )
        }
    )

    view = build_cost_view(state)
    text = render_summary_text(build_user_summary(state))

    assert view["priced_domains"] == ["body"]
    assert view["partial_total_basis"] == ""
    assert "合计" not in text


def test_a_blocked_domain_is_not_shown_as_a_domain_that_omitted_the_record() -> None:
    """The subgraph reports a status for every domain that ran, and the deterministic
    body assembly reports none of these facts. Letting it drop out of the table would
    read as "excluded on purpose" when it means "reported nothing"."""

    state: dict[str, Any] = {
        "node_status": {"layer_agent": "blocked"},
        "coverage": {
            "domain_layer": {
                "domain_status": {"body": "blocked", "cockpit": "supported"},
                "assessments": {
                    "cockpit": _assessment(
                        "cockpit",
                        [
                            _impact(
                                delta_value=100.0,
                                delta_unit="CNY",
                                delta_basis="per_vehicle",
                            )
                        ],
                    )
                },
            }
        },
    }

    view = build_cost_view(state)
    text = render_summary_text(build_user_summary(state))

    assert [row["domain"] for row in view["domains"]] == ["body", "cockpit"]
    assert view["missing_domains"] == ["body"]
    assert "body：未提供（依赖阻塞）" in text


def test_currency_aliases_are_summed_as_one_currency() -> None:
    """RMB, 元 and ¥ are the same money. A split spelling must not shrink the total,
    and every row must show the canonical code afterwards."""

    state = _state(
        {
            "body": _assessment(
                "body", [_impact(delta_value=100.0, delta_unit="RMB", delta_basis="per_vehicle")]
            ),
            "chassis": _assessment(
                "chassis", [_impact(delta_value=50.0, delta_unit="元", delta_basis="per_vehicle")]
            ),
            "cockpit": _assessment(
                "cockpit", [_impact(delta_value=25.0, delta_unit="¥", delta_basis="per_vehicle")]
            ),
        }
    )

    view = build_cost_view(state)

    assert view["partial_total"] == 175.0
    assert view["partial_total_unit"] == "CNY"
    assert view["excluded_from_total"] == []
    assert {row["delta_unit"] for row in view["domains"]} == {"CNY"}


def test_a_foreign_currency_is_shown_but_never_added() -> None:
    """The projection cannot convert, so adding would invent a rate."""

    state = _state(
        {
            "body": _assessment(
                "body", [_impact(delta_value=100.0, delta_unit="CNY", delta_basis="per_vehicle")]
            ),
            "chassis": _assessment(
                "chassis", [_impact(delta_value=500.0, delta_unit="USD", delta_basis="per_vehicle")]
            ),
        }
    )

    view = build_cost_view(state)
    text = render_summary_text(build_user_summary(state))

    assert view["partial_total"] == 100.0
    assert view["excluded_from_total"] == ["chassis"]
    assert "+500 USD/车" in text
    assert "非 CNY，未计入合计" in text
