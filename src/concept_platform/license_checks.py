"""Concept-stage license/regulation proofreading over license_rules.yaml.

The knowledge base reuses the deterministic rule engine and the same 24 vehicle
key metrics as the conflict checker, so every license conclusion quotes the
values the domain agents actually declared in this run.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

import yaml

from concept_platform.key_metrics import label_for_subject
from concept_platform.rule_checks import ConflictRuleEngine

LICENSE_RULE_FILE = (
    Path(__file__).resolve().parents[2] / "docs" / "agent-knowledge" / "license_rules.yaml"
)

EVIDENCE_LABELS = {
    "VERIFIED": "已核实",
    "INFERRED": "推断",
    "ASSUMED": "假设",
    "PLATFORM_DEFAULT": "平台兜底",
    "DERIVED": "推算",
    "UNKNOWN": "未知",
}


@dataclass(frozen=True)
class LicenseKnowledge:
    version: str
    updated: str
    engine: ConflictRuleEngine
    advisories: tuple[dict[str, Any], ...]


@lru_cache(maxsize=1)
def load_license_knowledge(path: Path | None = None) -> LicenseKnowledge:
    target = path or LICENSE_RULE_FILE
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        raise ValueError("License rule file must contain a mapping.")
    return LicenseKnowledge(
        version=str(data.get("version", "unknown")),
        updated=str(data.get("updated", "")),
        engine=ConflictRuleEngine.from_file(target),
        advisories=tuple(
            dict(item) for item in data.get("advisories") or () if isinstance(item, Mapping)
        ),
    )


def evaluate_license(
    claims: Sequence[Mapping[str, Any]],
    *,
    vehicle_class: str = "suv",
    variant: str = "progressive",
) -> dict[str, Any]:
    """Run the license knowledge base against this run's declared claims."""

    knowledge = load_license_knowledge()
    outcome = knowledge.engine.evaluate(
        claims, vehicle_class=vehicle_class, variant=variant
    )
    checks = [
        {
            "rule_id": item.rule_id,
            "title": item.title,
            "category": item.category,
            "severity": item.severity,
            "domains": list(item.domains),
            "decision": item.decision,
            "standard_ref": item.standard_ref,
            "reason": item.reason,
            "inputs": {
                key: {
                    "label": label_for_subject(key),
                    "value": value,
                }
                for key, value in item.inputs.items()
            },
            "missing_inputs": [label_for_subject(name) for name in item.missing_inputs],
        }
        for item in outcome.evaluations
    ]
    summary = {
        "PASS": sum(1 for item in checks if item["decision"] == "PASS"),
        "FAIL": sum(1 for item in checks if item["decision"] == "FAIL"),
        "UNKNOWN": sum(1 for item in checks if item["decision"] == "UNKNOWN"),
        "total": len(checks),
    }
    declared_defaults = [
        str(claim.get("subject"))
        for claim in claims
        if claim.get("evidence_class") == "PLATFORM_DEFAULT" and claim.get("subject")
    ]
    return {
        "version": knowledge.version,
        "updated": knowledge.updated,
        "summary": summary,
        "passed": summary["FAIL"] == 0 and summary["UNKNOWN"] == 0,
        "checks": checks,
        "advisories": [dict(item) for item in knowledge.advisories],
        "platform_defaults": [label_for_subject(name) for name in dict.fromkeys(declared_defaults)],
    }
