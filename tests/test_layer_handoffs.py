"""Unit contracts for the dependency-wave scheduler and the handoff ledger."""

from __future__ import annotations

from typing import Any

import pytest

from concept_platform.agents import AgentBackendValidationError
from concept_platform.assessment_schemas import LayerAssessment
from concept_platform.layer_agents import (
    HANDOFF_DEPS,
    MAX_HANDOFF_CLAIMS,
    build_handoff,
    build_status_handoff,
    handed_over_claims,
    plan_tool_waves,
    validate_handoff_refs,
)
from concept_platform.state import NodeStatus

MANIFEST = "sha256:handoff-manifest"


def assessment(
    domain: str,
    claims: list[dict[str, Any]] | None = None,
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
                    "property_id": "package_space",
                    "description": f"{domain} package impact.",
                    "engineering_implications": "Needs deterministic verification.",
                }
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
