"""User-facing projection of a finished graph run.

The graph state keeps full audit traces in ``coverage``. This module projects that
state into the small set of facts a user needs, keeping the ORIGINAL FULL TEXT of
concept, domain conclusions and property summary so the result can be verified.
Truncation is only applied by :func:`render_summary_text` for terminal display.

It is a pure function: it never mutates the state or touches external services.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from concept_platform.engineering_knowledge import PROPERTY_COST_MEK
from concept_platform.state import NodeStatus

_STATUS_LABEL: dict[str, str] = {
    NodeStatus.SUPPORTED.value: "有充分依据",
    NodeStatus.ASSUMPTION.value: "依赖假设",
    NodeStatus.UNKNOWN.value: "信息不足",
    NodeStatus.BLOCKED.value: "未完成",
    NodeStatus.FAIL.value: "未通过",
}

_VERDICT_LABEL: dict[str, str] = {
    "PASS": "通过",
    "CONDITIONAL": "有条件通过",
    "FAIL": "未通过",
    "INSUFFICIENT_INFORMATION": "信息不足",
}

#: The one property id that carries a cost increment (see 00-conflict-protocol §4).
#: Aliased rather than inlined so the projection keeps a name of its own, but the
#: value comes from the rubric table: a rename there cannot leave this filter dark.
_COST_PROPERTY_ID = PROPERTY_COST_MEK
#: Only per-vehicle amounts share a denominator; tooling and annualised figures do not.
_ADDITIVE_BASIS = "per_vehicle"
#: The platform reports cost in one currency. The projection cannot convert, so a
#: figure in another currency is displayed and excluded from the total rather than
#: silently added to a CNY sum.
_COST_CURRENCY = "CNY"

#: Models and catalogues spell the same currency several ways. Without this map a
#: domain reporting "RMB" drops out of the total and the sum reads as smaller than
#: it is, with nothing in the run reporting an error.
_CURRENCY_ALIASES: dict[str, str] = {
    "cny": "CNY",
    "rmb": "CNY",
    "yuan": "CNY",
    "rmb/yuan": "CNY",
    "人民币": "CNY",
    "元": "CNY",
    "¥": "CNY",
    "￥": "CNY",
}

_COST_EVIDENCE_LABEL: dict[str, str] = {
    "VERIFIED": "已验证",
    "INFERRED": "推断",
    "ASSUMED": "假设",
    "UNKNOWN": "无依据",
}

#: Models spell a basis loosely ("per-vehicle", "PER VEHICLE"). Without this map a
#: single hyphen silently drops the amount out of the total, and the sum reads as
#: zero while nothing in the run reports an error.
_BASIS_ALIASES: dict[str, str] = {
    "pervehicle": "per_vehicle",
    "per_veh": "per_vehicle",
    "vehicle": "per_vehicle",
    "oneoff": "one_off",
    "one_time": "one_off",
    "onetime": "one_off",
    "peryear": "annual",
    "yearly": "annual",
    "year": "annual",
}

_BASIS_SUFFIX: dict[str, str] = {
    "per_vehicle": "/车",
    "one_off": "/一次性",
    "annual": "/年",
}


def _normalize_basis(value: Any) -> str:
    """Return one canonical basis spelling so additivity is decided on meaning."""

    text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return _BASIS_ALIASES.get(text, text)


def _normalize_currency(value: Any) -> str:
    """Map the known spellings of the reporting currency onto one code.

    Unknown codes are upper-cased and kept: an amount in a currency the platform
    does not sum must stay visible, not be relabelled.
    """

    text = str(value or "").strip()
    if not text:
        return ""
    return _CURRENCY_ALIASES.get(text.lower().replace(" ", ""), text.upper())


def _basis_suffix(basis: str) -> str:
    """Name the denominator; a one-off mould cost is not a per-vehicle cost."""

    return _BASIS_SUFFIX.get(basis, "" if not basis else f"/{basis}")


def _status_text(value: Any) -> str:
    raw = value.value if isinstance(value, NodeStatus) else str(value or "")
    return _STATUS_LABEL.get(raw, raw or "未知")


def _full_text(value: Any) -> str:
    return str(value or "")


def _shorten(value: Any, limit: int = 60) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _domain_results(state: Mapping[str, Any]) -> list[dict[str, str]]:
    trace = state.get("coverage", {}).get("layer_agent_trace") or {}
    if not isinstance(trace, Mapping):
        return []
    results = trace.get("tool_results") or {}
    if not isinstance(results, Mapping):
        return []
    rows = []
    for domain, result in results.items():
        if not isinstance(result, Mapping):
            continue
        rows.append({"domain": str(domain), "conclusion": _full_text(result.get("summary"))})
    return rows


def _reality_evaluations(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    coverage = state.get("coverage") or {}
    items = coverage.get("reality_check_evaluations") or []
    rows = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        rows.append(
            {
                "rule_id": str(item.get("rule_id") or ""),
                "rule_version": str(item.get("rule_version") or ""),
                "metric_id": str(item.get("metric_id") or ""),
                "decision": str(item.get("decision") or ""),
                "hard_constraint": bool(item.get("hard_constraint")),
                "actual_value": str(item.get("actual_value")) if item.get("actual_value") is not None else "",
                "threshold": str(item.get("threshold")) if item.get("threshold") is not None else "",
                "upper_threshold": str(item.get("upper_threshold")) if item.get("upper_threshold") is not None else "",
                "unit": str(item.get("unit") or ""),
                "actual_unit": str(item.get("actual_unit") or ""),
                "delta": str(item.get("delta")) if item.get("delta") is not None else "",
                "reason": str(item.get("reason") or ""),
                "source_ref": str(item.get("source_ref") or ""),
                "source_version": str(item.get("source_version") or ""),
            }
        )
    return rows


def _property_result(state: Mapping[str, Any]) -> dict[str, str]:
    trace = state.get("coverage", {}).get("property_agent_trace") or {}
    if not isinstance(trace, Mapping):
        return {}
    verdict = str(trace.get("rubric_result") or "")
    return {
        "property_id": str(trace.get("property_id") or ""),
        "verdict": verdict,
        "verdict_label": _VERDICT_LABEL.get(verdict, verdict or "未评估"),
        "summary": _full_text(trace.get("aggregation_summary")),
    }


def _as_amount(value: Any) -> float | None:
    """Accept only real numbers; ``True`` and "150 CNY" are not amounts."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _domain_assessments(state: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """Find the per-domain facts whichever layer-agent runtime wrote them.

    Three shapes exist: the asyncio node's flat index, its nested trace, and the
    subgraph result payload. Only one is present per run. Reading all three is what
    keeps "no domain reported cost" distinguishable from "this runtime has no
    channel for cost" -- the second used to render as a fully missing table.
    """
    coverage = state.get("coverage") or {}
    if not isinstance(coverage, Mapping):
        return {}
    indexed = coverage.get("layer_agent_assessments")
    if isinstance(indexed, Mapping) and indexed:
        return {str(key): value for key, value in indexed.items() if isinstance(value, Mapping)}
    layer = coverage.get("domain_layer")
    if isinstance(layer, Mapping):
        rolled = layer.get("assessments")
        facts = {
            str(key): value for key, value in (rolled or {}).items() if isinstance(value, Mapping)
        } if isinstance(rolled, Mapping) else {}
        # The population is every domain that ran, not every domain that reported a
        # fact. Otherwise a domain like the deterministic body assembly disappears
        # from the table instead of showing up as a gap, which reads as "excluded"
        # when it actually means "reported nothing".
        statuses = layer.get("domain_status")
        if isinstance(statuses, Mapping) and statuses:
            return {str(name): facts.get(str(name), {}) for name in statuses}
        if facts:
            return facts
    trace = coverage.get("layer_agent_trace")
    results = trace.get("tool_results") if isinstance(trace, Mapping) else None
    if not isinstance(results, Mapping):
        return {}
    nested: dict[str, Mapping[str, Any]] = {}
    for domain, result in results.items():
        if isinstance(result, Mapping) and isinstance(result.get("assessment"), Mapping):
            nested[str(domain)] = result["assessment"]
    return nested


def _domain_statuses(state: Mapping[str, Any]) -> dict[str, str]:
    """Effective status per domain, so a blocked domain is not shown as one that
    simply forgot to submit a cost record."""

    coverage = state.get("coverage") or {}
    if not isinstance(coverage, Mapping):
        return {}
    layer = coverage.get("domain_layer")
    if isinstance(layer, Mapping):
        statuses = layer.get("domain_status")
        if isinstance(statuses, Mapping):
            return {str(key): str(value) for key, value in statuses.items()}
    trace = coverage.get("layer_agent_trace")
    results = trace.get("tool_results") if isinstance(trace, Mapping) else None
    if isinstance(results, Mapping):
        return {
            str(key): str(value.get("status") or "")
            for key, value in results.items()
            if isinstance(value, Mapping)
        }
    indexed = coverage.get("layer_agent_assessments")
    if isinstance(indexed, Mapping):
        return {
            str(key): str(value.get("status") or "")
            for key, value in indexed.items()
            if isinstance(value, Mapping)
        }
    return {}


def _cost_row(domain: str, assessment: Mapping[str, Any], status: str = "") -> dict[str, Any]:
    impacts = [
        item
        for item in (assessment.get("property_impacts") or ())
        if isinstance(item, Mapping) and str(item.get("property_id") or "") == _COST_PROPERTY_ID
    ]
    if not impacts:
        return {
            "domain": domain,
            "submitted": False,
            "priced": False,
            "mixed": False,
            "impact_count": 0,
            "statement": "",
            "engineering_implications": "",
            "delta_value": None,
            "delta_unit": "",
            "delta_basis": "",
            "delta_basis_raw": "",
            "evidence_class": "",
            "confidence": "",
            "source_ids": [],
            "reuse_declaration": "",
            "domain_status": status,
        }

    priced = [(item, _as_amount(item.get("delta_value"))) for item in impacts]
    priced = [(item, value) for item, value in priced if value is not None]
    if not priced:
        chosen = impacts[0]
        return {
            "domain": domain,
            "submitted": True,
            "priced": False,
            "mixed": False,
            "impact_count": len(impacts),
            "statement": str(chosen.get("description") or ""),
            "engineering_implications": str(chosen.get("engineering_implications") or ""),
            "delta_value": None,
            "delta_unit": _normalize_currency(chosen.get("delta_unit")),
            "delta_basis": _normalize_basis(chosen.get("delta_basis")),
            "delta_basis_raw": str(chosen.get("delta_basis") or ""),
            "evidence_class": str(chosen.get("evidence_class") or ""),
            "confidence": str(chosen.get("confidence") or ""),
            "source_ids": [str(ref) for ref in (chosen.get("source_ids") or ())],
        "reuse_declaration": str(chosen.get("reuse_declaration") or ""),
        "domain_status": status,
    }

    # A domain may split its increment per component. Sum the parts that share a
    # denominator; never pick one and drop the others, which would lose money.
    head, _ = priced[0]
    basis = _normalize_basis(head.get("delta_basis"))
    unit = _normalize_currency(head.get("delta_unit"))
    same = [
        value
        for item, value in priced
        if _normalize_basis(item.get("delta_basis")) == basis
        and _normalize_currency(item.get("delta_unit")) == unit
    ]
    return {
        "domain": domain,
        "submitted": True,
        "priced": True,
        "mixed": len(same) != len(priced),
        "impact_count": len(impacts),
        "statement": str(head.get("description") or ""),
        "engineering_implications": str(head.get("engineering_implications") or ""),
        "delta_value": round(sum(same), 2),
        "delta_unit": unit,
        "delta_basis": basis,
        "delta_basis_raw": str(head.get("delta_basis") or ""),
        "evidence_class": str(head.get("evidence_class") or ""),
        "confidence": str(head.get("confidence") or ""),
        "source_ids": [str(ref) for ref in (head.get("source_ids") or ())],
        "reuse_declaration": str(head.get("reuse_declaration") or ""),
        "domain_status": status,
    }


def build_cost_view(state: Mapping[str, Any]) -> dict[str, Any]:
    """Project each domain's cost increment without inventing a vehicle total.

    Only per-vehicle amounts in a single currency are summed. Everything else
    keeps a row of its own, so a one-off tooling figure can never be added to a
    per-vehicle increment and presented as a vehicle cost. A domain that reported
    nothing is listed as missing rather than counted as zero — an incomplete
    total must never read as a complete one at the approval gate.
    """
    assessments = _domain_assessments(state)
    statuses = _domain_statuses(state)
    rows = [
        _cost_row(domain, assessments[domain], statuses.get(domain, "")) for domain in assessments
    ]

    missing = [row["domain"] for row in rows if not row["submitted"]]
    unpriced = [row["domain"] for row in rows if row["submitted"] and not row["priced"]]
    priced = [row["domain"] for row in rows if row["priced"]]

    additive = [row for row in rows if row["priced"] and row["delta_basis"] == _ADDITIVE_BASIS]
    # An amount with no unit cannot be added to anything, not even to another amount
    # that also has no unit; an amount in another currency cannot be added without a
    # rate. Both stay visible as their own row and are named as excluded.
    matched = [row for row in additive if row["delta_unit"] == _COST_CURRENCY]
    excluded = [row["domain"] for row in additive if row["delta_unit"] != _COST_CURRENCY]
    total = round(sum(float(row["delta_value"] or 0.0) for row in matched), 2)

    return {
        "domains": rows,
        "domain_count": len(rows),
        "missing_domains": missing,
        "unpriced_domains": unpriced,
        "priced_domains": priced,
        "excluded_from_total": excluded,
        "partial_total": total,
        "partial_total_unit": _COST_CURRENCY if matched else "",
        "partial_total_basis": _ADDITIVE_BASIS if matched else "",
        "total_is_partial": bool(rows) and len(matched) < len(rows),
    }


def build_user_summary(state: Mapping[str, Any]) -> dict[str, Any]:
    """Project the full state into a verification-ready dictionary with full text."""
    coverage = state.get("coverage") or {}
    statuses = state.get("node_status") or {}
    overall = statuses.get("reality_check") or statuses.get("property_agent") or ""

    return {
        "concept": _full_text(coverage.get("selected_concept")),
        "domains": _domain_results(state),
        "cost": build_cost_view(state),
        "property": _property_result(state),
        "reality_check": {
            "decision": str(coverage.get("reality_check_decision") or ""),
            "status": _status_text(statuses.get("reality_check")),
            "rule_snapshot": str(coverage.get("reality_check_rule_snapshot") or ""),
            "evaluations": _reality_evaluations(state),
        },
        "overall_status": _status_text(overall),
    }


def render_summary_text(summary: Mapping[str, Any]) -> str:
    """Render a compact text block for the terminal (truncates long fields)."""
    lines = ["概念工程评估摘要", "=" * 40]
    lines.append(f"输入概念：{_shorten(summary.get('concept'), 70)}")

    domains = summary.get("domains") or []
    lines.append("")
    lines.append("领域架构分析：")
    if domains:
        for row in domains:
            lines.append(f"  - {row['domain']}：{_shorten(row['conclusion'])}")
    else:
        lines.append("  （无）")

    prop = summary.get("property") or {}
    lines.append("")
    lines.append("属性评估：")
    if prop:
        lines.append(
            f"  {prop.get('property_id') or 'property'}：{prop.get('verdict_label') or '-'}"
        )
        lines.append(f"  说明：{_shorten(prop.get('summary'))}")
    else:
        lines.append("  （无）")

    cost_rows = (summary.get("cost") or {}).get("domains") or []
    if cost_rows:
        cost = summary["cost"]
        lines.append("")
        lines.append("成本影响（分域）：")
        for row in cost_rows:
            if not row.get("submitted"):
                # A domain that never ran has not "not provided" a figure; it could
                # not. Saying so keeps a blocked dependency from reading as an
                # omission the domain could have filled.
                suffix = {"blocked": "（依赖阻塞）", "fail": "（执行失败）"}.get(
                    row.get("domain_status") or "", ""
                )
                lines.append(f"  - {row['domain']}：未提供{suffix}")
                continue
            raw = row.get("evidence_class") or ""
            label = _COST_EVIDENCE_LABEL.get(raw, raw or "无依据")
            if not row.get("priced"):
                lines.append(f"  - {row['domain']}：未量化（{label}）")
                continue
            amount = float(row["delta_value"])
            unit = row.get("delta_unit") or ""
            suffix = _basis_suffix(row.get("delta_basis") or "")
            mixed = "，多项不同口径" if row.get("mixed") else ""
            if not unit:
                excluded = "，未标单位，未计入合计"
            elif unit != _COST_CURRENCY:
                excluded = f"，非 {_COST_CURRENCY}，未计入合计"
            else:
                excluded = ""
            lines.append(
                f"  - {row['domain']}：{amount:+.0f} {unit}{suffix}（{label}{mixed}{excluded}）"
            )
        # Only print a total when at least one per-vehicle amount exists; a total
        # of 0 would read as "this concept adds no cost" instead of "no basis".
        if cost.get("partial_total_basis"):
            gaps = list(cost.get("missing_domains") or [])
            gaps += list(cost.get("unpriced_domains") or [])
            note = f"，部分，缺 {'、'.join(gaps)}" if gaps else ""
            total = float(cost.get("partial_total") or 0)
            lines.append(f"  合计：{total:+.0f} {cost.get('partial_total_unit') or ''}/车{note}")

    check = summary.get("reality_check") or {}
    lines.append("")
    lines.append(f"现实校验：{check.get('decision') or '-'}（{check.get('status') or '-'}）")
    for item in check.get("evaluations") or []:
        actual = item.get("actual_value") or "-"
        threshold = item.get("threshold") or "-"
        unit = item.get("unit") or ""
        lines.append(
            f"  规则 {item.get('rule_id')} [{item.get('decision')}] "
            f"{item.get('metric_id')}={actual}{item.get('actual_unit') or unit} "
            f"阈值 {threshold}{unit} delta={item.get('delta') or '-'}"
        )
        lines.append(f"    原因：{item.get('reason')}")
    lines.append(f"总体状态：{summary.get('overall_status') or '-'}")
    return "\n".join(lines)
