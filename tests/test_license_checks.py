"""License knowledge base must stay aligned with the KPI declaration table."""

from __future__ import annotations

from demo_fixtures import KPI_DEMO_VALUES

from concept_platform.license_checks import evaluate_license, load_license_knowledge


def _demo_claims():
    claims = []
    for domain, items in KPI_DEMO_VALUES.items():
        for subject, value in items:
            if value is None:
                value = 2900 if domain == "body" else 2800
            claims.append(
                {
                    "domain": domain,
                    "subject": subject,
                    "value": value,
                    "unit": None,
                    "baseline": None,
                    "evidence_class": "ASSUMED",
                    "confidence": "LOW",
                    "statement": "demo claim",
                }
            )
    return claims


def test_license_knowledge_loads_and_covers_kpis() -> None:
    knowledge = load_license_knowledge()
    assert knowledge.version == "1.0"
    assert len(knowledge.engine.rules) == 7
    assert knowledge.advisories
    rule_ids = {rule.id for rule in knowledge.engine.rules}
    assert "LIC-GB1589-01" in rule_ids
    assert "LIC-EV-03" in rule_ids


def test_license_evaluation_uses_declared_values() -> None:
    result = evaluate_license(_demo_claims(), vehicle_class="suv")
    assert result["summary"] == {"PASS": 6, "FAIL": 1, "UNKNOWN": 0, "total": 7}
    checks = {item["rule_id"]: item for item in result["checks"]}
    assert checks["LIC-GB1589-01"]["decision"] == "PASS"
    assert "1890" in checks["LIC-GB1589-01"]["reason"]
    assert checks["LIC-EV-03"]["decision"] == "FAIL"
    assert "15.5" in checks["LIC-EV-03"]["reason"]
    assert result["passed"] is False


def test_license_missing_claim_stays_unknown() -> None:
    claims = [
        claim
        for claim in _demo_claims()
        if claim["subject"] != "body.overall_width_mm"
    ]
    result = evaluate_license(claims, vehicle_class="suv")
    width = next(item for item in result["checks"] if item["rule_id"] == "LIC-GB1589-01")
    assert width["decision"] == "UNKNOWN"
    assert width["missing_inputs"]
