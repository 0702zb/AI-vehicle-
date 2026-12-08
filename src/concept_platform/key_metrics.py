"""Whole-vehicle key metrics: the single source for claim contracts.

Concept-stage domain agents may only declare the metrics listed in
``docs/agent-knowledge/vehicle-kpis.yaml``; the conflict rule engine checks the
same set. Keeping one canonical table is what stops the two drifting apart.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

DEFAULT_KPI_FILE = (
    Path(__file__).resolve().parents[2] / "docs" / "agent-knowledge" / "vehicle-kpis.yaml"
)

KIND_NUMBER = "number"
KIND_BOOL = "bool"
KIND_LEVEL = "level"

#: Placeholder strings that mean "no value", not a value. They appear when a
#: model writes UNKNOWN/待定 instead of a best estimate; rules must treat them
#: as missing inputs instead of comparing them as text.
PLACEHOLDER_VALUES = frozenset(
    {
        "",
        "unknown",
        "未知",
        "待定",
        "未定",
        "未声明",
        "未提供",
        "未评估",
        "待确认",
        "暂无",
        "无数据",
        "不确定",
        "tbd",
        "tbc",
        "n/a",
        "na",
        "none",
        "null",
        "nan",
        "-",
        "--",
        "—",
        "?",
        "??",
    }
)

_TRUE_WORDS = frozenset({"true", "yes", "y", "是", "有", "已声明", "已定义"})
_FALSE_WORDS = frozenset({"false", "no", "n", "否", "无", "没有", "未声明", "未定义"})

_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
_NUMBER_WITH_UNIT_RE = re.compile(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*([A-Za-z%‰°·/^0-9]+)$")


def coerce_scalar(value: Any) -> Any:
    """Normalize one claim value for numeric rule checks.

    Models routinely emit numbers as strings ("2900", "400 V"). Rules must
    compare them numerically, so numeric strings are converted; placeholder
    strings (UNKNOWN/待定/null/…) become ``None`` so rules report them as
    missing inputs instead of comparing them lexicographically.
    """

    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return int(value) if isinstance(value, float) and value.is_integer() else value
    if not isinstance(value, str):
        return None
    text = value.strip()
    lowered = text.lower()
    if lowered in PLACEHOLDER_VALUES:
        return None
    if lowered in _TRUE_WORDS:
        return True
    if lowered in _FALSE_WORDS:
        return False
    if _NUMBER_RE.match(text):
        return _to_number(text)
    match = _NUMBER_WITH_UNIT_RE.match(text)
    if match and not match.group(2).isdigit():
        return _to_number(match.group(1))
    return text


def _to_number(text: str) -> int | float:
    number = float(text)
    return int(number) if number.is_integer() else number


def is_concrete_scalar(value: Any) -> bool:
    """True when the value carries an actual number/bool/level, not a placeholder."""

    return coerce_scalar(value) is not None


def domain_labels() -> dict[str, str]:
    return {
        "body": "车身",
        "cabin": "座舱",
        "chassis": "底盘",
        "powertrain": "动力总成",
        "adas": "智驾",
        "ee": "电子电气",
    }


@lru_cache(maxsize=1)
def _default_subject_labels() -> dict[str, str]:
    return {metric.subject: metric.name for metric in load_key_metrics()}


def subject_labels(metrics: tuple[KeyMetric, ...] | None = None) -> dict[str, str]:
    """Map English claim subjects to the plain-Chinese KPI names for display."""

    if metrics is None:
        return dict(_default_subject_labels())
    return {metric.subject: metric.name for metric in metrics}


def label_for_subject(subject: str) -> str:
    """Chinese display name for one subject; unknown subjects stay verbatim."""

    return _default_subject_labels().get(subject, subject)


def labels_for_subjects(subjects: Any) -> list[str]:
    return [label_for_subject(str(subject)) for subject in subjects]


@dataclass(frozen=True)
class KeyMetric:
    domain: str
    subject: str
    name: str
    unit: str
    kind: str
    hint: str = ""
    rules: tuple[str, ...] = ()
    fallback: Any = None


def load_key_metrics(path: Path | None = None) -> tuple[KeyMetric, ...]:
    target = path or DEFAULT_KPI_FILE
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Vehicle KPI file must contain a mapping.")
    metrics: list[KeyMetric] = []
    seen: set[str] = set()
    for domain, rows in (data.get("kpis") or {}).items():
        for row in rows or ():
            subject = str(row.get("subject", "")).strip()
            if not subject:
                raise ValueError(f"Vehicle KPI under {domain} has no subject.")
            if subject in seen:
                raise ValueError(f"Duplicate vehicle KPI subject: {subject}")
            seen.add(subject)
            metrics.append(
                KeyMetric(
                    domain=str(domain),
                    subject=subject,
                    name=str(row.get("name", subject)),
                    unit=str(row.get("unit", "") or ""),
                    kind=str(row.get("kind", KIND_NUMBER)),
                    hint=str(row.get("hint", "")),
                    rules=tuple(str(item) for item in row.get("rules") or ()),
                    fallback=row.get("fallback"),
                )
            )
    if not metrics:
        raise ValueError("Vehicle KPI file defines no metrics.")
    missing_fallback = [metric.subject for metric in metrics if metric.fallback is None]
    if missing_fallback:
        raise ValueError(
            "Vehicle KPIs without a platform fallback value: "
            + ", ".join(missing_fallback)
        )
    return tuple(metrics)


def key_metric_inputs_by_domain(
    metrics: tuple[KeyMetric, ...] | None = None,
) -> dict[str, tuple[str, ...]]:
    """Ordered KPI subjects each domain must declare, keyed by domain id."""

    table: dict[str, list[str]] = {}
    for metric in metrics if metrics is not None else load_key_metrics():
        table.setdefault(metric.domain, []).append(metric.subject)
    return {domain: tuple(subjects) for domain, subjects in table.items()}


def metrics_by_domain(
    metrics: tuple[KeyMetric, ...] | None = None,
) -> dict[str, tuple[KeyMetric, ...]]:
    table: dict[str, list[KeyMetric]] = {}
    for metric in metrics if metrics is not None else load_key_metrics():
        table.setdefault(metric.domain, []).append(metric)
    return {domain: tuple(items) for domain, items in table.items()}


def metric_value_kind(metric: KeyMetric) -> str:
    """Human hint for the contract line, e.g. ``mm 数值`` / ``布尔 true/false``."""

    if metric.kind == KIND_BOOL:
        return "布尔 true/false"
    if metric.kind == KIND_LEVEL:
        return "等级文本（L2/L2+/L3）"
    unit = metric.unit if metric.unit not in ("", "-") else ""
    return f"{unit} 数值" if unit else "数值"


def render_contract_line(metric: KeyMetric) -> str:
    hint = f"；{metric.hint}" if metric.hint else ""
    return f"- {metric.subject}（{metric.name}，{metric_value_kind(metric)}{hint}）"


def kpi_subjects(metrics: tuple[KeyMetric, ...] | None = None) -> frozenset[str]:
    return frozenset(
        metric.subject for metric in (metrics if metrics is not None else load_key_metrics())
    )


def metric_payload(
    claims: dict[str, Any], metrics: tuple[KeyMetric, ...] | None = None
) -> list[dict[str, Any]]:
    """KPI rows for the web UI: declared value plus provenance, or a gap marker."""

    rows: list[dict[str, Any]] = []
    for metric in metrics if metrics is not None else load_key_metrics():
        claim = claims.get(metric.subject) or {}
        value = coerce_scalar(claim.get("value"))
        rows.append(
            {
                "domain": metric.domain,
                "subject": metric.subject,
                "name": metric.name,
                "unit": metric.unit,
                "kind": metric.kind,
                "value": value,
                "declared": value is not None,
                "evidence_class": claim.get("evidence_class"),
                "confidence": claim.get("confidence"),
                "statement": claim.get("statement"),
                "rules": list(metric.rules),
            }
        )
    return rows


def complete_key_metric_claims(
    claims: list[dict[str, Any]],
    metrics: tuple[KeyMetric, ...] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Append platform fallback claims for KPIs without a concrete value.

    Runs right before rule evaluation so every rule always receives numeric
    inputs; injected claims are labelled ``PLATFORM_DEFAULT`` and returned so the
    report/UI can list them.
    """

    table = metrics if metrics is not None else load_key_metrics()
    declared: set[str] = set()
    for claim in claims:
        subject = str(claim.get("subject", ""))
        if not subject:
            continue
        domain = str(claim.get("domain") or claim.get("layer_id") or "")
        key = subject if "." in subject or not domain else f"{domain}.{subject}"
        if coerce_scalar(claim.get("value")) is not None:
            declared.add(key)
    completed = list(claims)
    injected: list[str] = []
    for metric in table:
        if metric.subject in declared or metric.fallback is None:
            continue
        completed.append(
            {
                "domain": metric.domain,
                "subject": metric.subject,
                "value": metric.fallback,
                "unit": None if metric.unit in ("", "-") else metric.unit,
                "baseline": "平台经验默认值",
                "evidence_class": "PLATFORM_DEFAULT",
                "confidence": "LOW",
                "statement": (
                    f"没有领域声明具体值，平台按 KPI 标准经验中值 {metric.fallback} "
                    "参与数值校核；需领域/DRE 确认。"
                ),
            }
        )
        injected.append(metric.subject)
    return completed, injected
