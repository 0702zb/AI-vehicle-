"""Typed, auditable evaluation of docs/agent-knowledge/conflict_rules.yaml.

No ``eval``/``exec`` is used. Rule expressions are parsed with ``ast`` and only a
small allowlist of nodes and functions is interpreted. Missing inputs remain
UNKNOWN and are recorded with the YAML on_missing category.
"""

from __future__ import annotations

import ast
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from concept_platform.artifacts import ArtifactStore
from concept_platform.engineering_knowledge import DOMAIN_PACKS
from concept_platform.key_metrics import (
    coerce_scalar,
    complete_key_metric_claims,
    kpi_subjects,
    label_for_subject,
    load_key_metrics,
)
from concept_platform.state import NodeStatus, RunState

DEFAULT_RULE_FILE = (
    Path(__file__).resolve().parents[2] / "docs" / "agent-knowledge" / "conflict_rules.yaml"
)
MAX_REGENERATION_ROUNDS = 2
LAYER_DOMAINS = frozenset(DOMAIN_PACKS)
PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
TEMPLATE_FIELD_RE = re.compile(r"\{([^{}]+)\}")


class MissingInput(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


class RuleSpec(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True)

    id: str = Field(min_length=1)
    category: str = Field(min_length=1)
    severity: str = Field(min_length=1)
    domains: tuple[str, ...]
    subject: str = Field(min_length=1)
    title: str = ""
    rationale: str = ""
    expression: str = Field(min_length=1)
    inputs: tuple[str, ...] = ()
    text_inputs: tuple[str, ...] = ()
    params: dict[str, Any] = Field(default_factory=dict)
    standard_ref: str = ""
    reason_template: str = ""
    pass_template: str = ""
    unknown_hint: str = ""
    regeneration: dict[str, str] = Field(default_factory=dict)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "RuleSpec":
        check = raw.get("check") or {}
        if not isinstance(check, Mapping) or "expr" not in check:
            raise ValueError(f"Rule {raw.get('id')} has no check.expr.")
        inputs = tuple(check.get("inputs") or ())
        text_inputs = tuple(check.get("text_inputs") or ())
        unknown_text = [name for name in text_inputs if name not in inputs]
        if unknown_text:
            raise ValueError(
                f"Rule {raw.get('id')} declares text_inputs outside check.inputs: "
                + ", ".join(unknown_text)
            )
        return cls(
            id=str(raw["id"]),
            category=str(raw.get("category", "C6_INTERFACE_GAP")),
            severity=str(raw.get("severity", "MINOR")),
            domains=tuple(raw.get("domains") or ()),
            subject=str(raw.get("subject", "")),
            title=str(raw.get("title", "")),
            rationale=str(raw.get("rationale", "")),
            expression=" ".join(str(check["expr"]).split()),
            inputs=inputs,
            text_inputs=text_inputs,
            params={
                key: value
                for key, value in check.items()
                if key not in ("expr", "text_inputs")
            },
            standard_ref=str(raw.get("standard_ref", "")),
            reason_template=str(raw.get("reason_template", "")),
            pass_template=str(raw.get("pass_template", "")),
            unknown_hint=str(raw.get("unknown_hint", "")),
            regeneration={
                str(key): str(value)
                for key, value in (raw.get("regeneration") or {}).items()
                if key != "note"
            },
        )


class RuleEvaluationDetail(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: str
    category: str
    severity: str
    domains: tuple[str, ...]
    subject: str
    title: str = ""
    rationale: str = ""
    decision: str
    expression: str
    inputs: dict[str, Any] = Field(default_factory=dict)
    missing_inputs: tuple[str, ...] = ()
    numeric_inputs: dict[str, float] = Field(default_factory=dict)
    deviation: float | None = None
    deviation_unit: str | None = None
    standard_ref: str
    reason: str
    reason_code: str = ""
    reason_template: str
    regeneration: dict[str, str] = Field(default_factory=dict)


class ConflictRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    conflict_id: str
    rule_id: str
    title: str = ""
    category: str
    severity: str
    domains: tuple[str, ...]
    subject: str
    claims: dict[str, Any]
    required_relation: str
    deviation: float | None
    deviation_unit: str | None
    why: str
    standard_ref: str
    regeneration: dict[str, str]
    tradeoff: bool = False


class RuleEngineOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_version: str
    evaluations: tuple[RuleEvaluationDetail, ...]
    conflicts: tuple[ConflictRecord, ...]
    summary: dict[str, int]
    decision: str
    next_actions: tuple[str, ...]
    affected_domains: tuple[str, ...]
    unaffected_domains: tuple[str, ...]
    evaluated_claims: dict[str, Any]
    platform_default_inputs: tuple[str, ...] = ()


def _consistency(left: float, right: float, pct: float) -> bool:
    scale = max(abs(left), abs(right), 1e-9)
    return abs(left - right) / scale * 100 <= pct


def _implies(premise: bool, conclusion: bool) -> bool:
    return (not premise) or bool(conclusion)


def _pairwise_distinct(*values: Any) -> bool:
    return len({str(value) for value in values}) == len(values)


_FUNCTIONS = {
    "abs": abs,
    "min": min,
    "max": max,
    "tan": math.tan,
    "sin": math.sin,
    "cos": math.cos,
    "implies": _implies,
    "consistency": _consistency,
    "pairwise_distinct": _pairwise_distinct,
    "min_gap": lambda left, right, gap: abs(left - right) >= gap,
    "overlap": lambda left_min, left_max, right_min, right_max: not (
        left_max <= right_min or right_max <= left_min
    ),
    "sum_le": lambda *values: sum(values[:-1]) <= values[-1],
}


def _evaluate_node(node: ast.AST, values: Mapping[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _evaluate_node(node.body, values)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in values:
            raise MissingInput(node.id)
        return values[node.id]
    if isinstance(node, ast.Attribute):
        parts: list[str] = []
        current: ast.AST = node
        while isinstance(current, ast.Attribute):
            parts.append(current.attr)
            current = current.value
        if not isinstance(current, ast.Name):
            raise ValueError("Nested attribute access is not allowed in rules.")
        key = current.id + "." + ".".join(reversed(parts))
        if key not in values:
            raise MissingInput(key)
        return values[key]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_evaluate_node(node.operand, values)
    if isinstance(node, ast.BoolOp):
        results = [_evaluate_node(item, values) for item in node.values]
        return all(results) if isinstance(node.op, ast.And) else any(results)
    if isinstance(node, ast.BinOp):
        left = _evaluate_node(node.left, values)
        right = _evaluate_node(node.right, values)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        raise ValueError("Unsupported arithmetic operator.")
    if isinstance(node, ast.Compare):
        left = _evaluate_node(node.left, values)
        for operator, comparator in zip(node.ops, node.comparators):
            right = _evaluate_node(comparator, values)
            if isinstance(operator, ast.Eq):
                ok = left == right
            elif isinstance(operator, ast.NotEq):
                ok = left != right
            elif isinstance(operator, ast.Lt):
                ok = left < right
            elif isinstance(operator, ast.LtE):
                ok = left <= right
            elif isinstance(operator, ast.Gt):
                ok = left > right
            elif isinstance(operator, ast.GtE):
                ok = left >= right
            else:
                raise ValueError("Unsupported comparison operator.")
            if not ok:
                return False
            left = right
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        function = _FUNCTIONS.get(node.func.id)
        if function is None:
            raise ValueError(f"Function {node.func.id} is not in the rule allowlist.")
        return function(*(_evaluate_node(arg, values) for arg in node.args))
    raise ValueError(f"Unsupported expression node: {type(node).__name__}")


def _placeholder_values(rule: RuleSpec, tolerances: Mapping[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = dict(tolerances)
    for key, value in rule.params.items():
        if not isinstance(value, (int, float)):
            continue
        values[key] = value
        if key.endswith("_mm"):
            values[key[:-3]] = value
    if "tol_v" in values:
        values["tol"] = values["tol_v"]
    return values


def _class_values(data: Mapping[str, Any], vehicle_class: str) -> dict[str, Any]:
    defaults = (data.get("vehicle_class_defaults") or {}).get(vehicle_class) or {}
    result: dict[str, Any] = {}
    for key, value in defaults.items():
        if isinstance(value, (list, tuple)) and len(value) == 2:
            base = key.removesuffix("_mm").removesuffix("_m2")
            result[f"{base}_min"] = value[0]
            result[f"{base}_max"] = value[1]
        else:
            result[key] = value
    return result


def _variant_values(data: Mapping[str, Any], variant: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for rule in data.get("rules") or ():
        table = (rule.get("check") or {}).get("variant_table")
        if not isinstance(table, Mapping) or variant not in table:
            continue
        rule_id = str(rule.get("id", "")).lower()
        value = table[variant]
        if "cop" in rule_id:
            result["min_cop_pct"] = value
        elif "trl" in rule_id:
            result["min_trl"] = value
        else:
            result["variant_value"] = value
    return result


def _numeric(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _deviation(values: Mapping[str, Any], rule: RuleSpec) -> tuple[float | None, str | None]:
    numeric = {
        key: number
        for key, value in values.items()
        if (number := _numeric(value)) is not None
    }
    ordered = [numeric[key] for key in rule.inputs if key in numeric]
    if len(ordered) >= 2:
        return abs(ordered[0] - ordered[1]), _unit_for(rule.inputs[0])
    return None, None


def _unit_for(key: str) -> str | None:
    for suffix, unit in (
        ("_mm", "mm"),
        ("_kg", "kg"),
        ("_kw", "kW"),
        ("_kwh", "kWh"),
        ("_nm", "Nm"),
        ("_pct", "%"),
        ("_v", "V"),
        ("_deg", "deg"),
        ("_gbps", "Gbps"),
    ):
        if key.endswith(suffix):
            return unit
    return None


def _render_template(template: str, values: Mapping[str, Any]) -> str:
    """Render ``{domain.subject}`` placeholders that ``str.format`` cannot resolve.

    ``str.format`` splits ``{body.wheelbase_mm}`` into an attribute access on
    ``body``, so every dotted template silently fell back to a machine token.
    Substituting whole keys keeps the reason text authored in the YAML.
    """

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise KeyError(key)
        return str(values[key])

    return TEMPLATE_FIELD_RE.sub(replace, template)


def _format_inputs(input_values: Mapping[str, Any]) -> str:
    parts: list[str] = []
    for key, value in input_values.items():
        unit = _unit_for(key)
        parts.append(
            f"{label_for_subject(key)}={value}" + (f" {unit}" if unit else "")
        )
    return "，".join(parts) if parts else "无可用输入"


def _default_pass_reason(rule: RuleSpec, input_values: Mapping[str, Any]) -> str:
    basis = f"依据：{rule.standard_ref}" if rule.standard_ref else f"规则：{rule.subject}"
    return f"校核通过：{_format_inputs(input_values)} 满足规则关系；{basis}。"


def _default_fail_reason(rule: RuleSpec, input_values: Mapping[str, Any]) -> str:
    basis = f"依据：{rule.standard_ref}" if rule.standard_ref else f"规则：{rule.subject}"
    return f"校核不通过：{_format_inputs(input_values)} 不满足规则关系；{basis}。"


def _unknown_reason(rule: RuleSpec, missing: Sequence[str], reason_code: str) -> str:
    if missing:
        hint = (
            f"；{rule.unknown_hint}"
            if rule.unknown_hint
            else f"；本条归入 {rule.category}，请领域 Agent 给出具体数值后复评"
        )
        return "缺少输入：" + ", ".join(label_for_subject(name) for name in missing) + hint + "。"
    return f"无法判定：{reason_code}。"


class ConflictRuleEngine:
    """Deterministic evaluator for the YAML rule catalog."""

    def __init__(self, data: Mapping[str, Any]) -> None:
        self._data = data
        self.rules = tuple(RuleSpec.from_mapping(raw) for raw in data.get("rules") or ())
        ids = [rule.id for rule in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("Conflict rule catalog contains duplicate rule IDs.")

    @classmethod
    def from_file(cls, path: Path | None = None) -> "ConflictRuleEngine":
        target = path or DEFAULT_RULE_FILE
        data = yaml.safe_load(target.read_text(encoding="utf-8"))
        if not isinstance(data, Mapping):
            raise ValueError("Conflict rule file must contain a mapping.")
        engine = cls(data)
        engine._validate_against_key_metrics(kpi_subjects(load_key_metrics()))
        return engine

    def _validate_against_key_metrics(self, subjects: frozenset[str]) -> None:
        """Every rule input must be a declared key metric or a class parameter.

        This is the guard that keeps the rule catalog and the agent claim
        contract from drifting apart again.
        """

        external_prefixes = {"cls", "premise"}
        violations = [
            f"{rule.id}:{name}"
            for rule in self.rules
            for name in rule.inputs
            if name.partition(".")[0] not in external_prefixes and name not in subjects
        ]
        if violations:
            raise ValueError(
                "Conflict rules reference subjects outside the vehicle key metrics "
                "(docs/agent-knowledge/vehicle-kpis.yaml): " + ", ".join(violations)
            )

    def build_values(
        self,
        claims: Sequence[Mapping[str, Any]],
        premises: Mapping[str, Any] | None = None,
        vehicle_class: str = "sedan",
        variant: str = "progressive",
    ) -> dict[str, Any]:
        values: dict[str, Any] = {
            "cls": _class_values(self._data, vehicle_class),
            "variant": _variant_values(self._data, variant),
        }
        for key, value in values["cls"].items():
            values.setdefault(f"cls.{key}", value)
        for claim in claims:
            subject = str(claim.get("subject", ""))
            if not subject:
                continue
            domain = str(claim.get("domain") or claim.get("layer_id") or "")
            key = subject if "." in subject or not domain else f"{domain}.{subject}"
            value = coerce_scalar(claim.get("value"))
            if value is None:
                continue
            values[key] = value
        for key, value in (premises or {}).items():
            values[f"premise.{key}"] = value
        for key, value in values.get("variant", {}).items():
            values.setdefault(key, value)
        return values

    def evaluate(
        self,
        claims: Sequence[Mapping[str, Any]],
        *,
        premises: Mapping[str, Any] | None = None,
        vehicle_class: str = "sedan",
        variant: str = "progressive",
        round_index: int = 0,
        platform_default_inputs: Sequence[str] = (),
    ) -> RuleEngineOutcome:
        values = self.build_values(claims, premises, vehicle_class, variant)
        claim_records: dict[str, Mapping[str, Any]] = {}
        for claim in claims:
            subject = str(claim.get("subject", ""))
            if not subject:
                continue
            domain = str(claim.get("domain") or claim.get("layer_id") or "")
            key = subject if "." in subject or not domain else f"{domain}.{subject}"
            claim_records[key] = claim
        tolerances = self._data.get("tolerances") or {}
        evaluations: list[RuleEvaluationDetail] = []
        conflicts: list[ConflictRecord] = []
        affected: set[str] = set()
        summary = {"PASS": 0, "FAIL": 0, "UNKNOWN": 0}
        for rule in self.rules:
            placeholders = _placeholder_values(rule, tolerances)
            expression = PLACEHOLDER_RE.sub(
                lambda match: str(placeholders.get(match.group(1), f"<{match.group(1)}>")),
                rule.expression,
            )
            expression = expression.replace("variant.pairwise_distinct", "pairwise_distinct")
            expression = expression.replace("true", "True").replace("false", "False")
            missing: tuple[str, ...] = ()
            decision = "UNKNOWN"
            reason_code = ""
            textual = tuple(
                name
                for name in rule.inputs
                if isinstance(values.get(name), str) and name not in rule.text_inputs
            )
            if textual:
                missing = tuple(
                    dict.fromkeys(
                        [name for name in rule.inputs if name not in values] + list(textual)
                    )
                )
                reason_code = f"non_numeric_input:{textual[0]}"
            else:
                try:
                    tree = ast.parse(expression, mode="eval")
                    result = _evaluate_node(tree, values)
                    decision = "PASS" if result else "FAIL"
                    reason_code = (
                        "rule_relation_holds" if result else "rule_relation_violated"
                    )
                except MissingInput as exc:
                    missing = tuple(
                        dict.fromkeys(
                            [name for name in rule.inputs if name not in values] + [exc.name]
                        )
                    )
                    reason_code = f"missing_input:{exc.name}"
                except (SyntaxError, ValueError, TypeError, ZeroDivisionError) as exc:
                    reason_code = f"rule_evaluation_error:{type(exc).__name__}"

            input_values = {
                name: values.get(name) for name in rule.inputs if name in values
            }
            deviation, unit = _deviation(input_values, rule)
            format_values = {
                **values,
                **placeholders,
                "variant": variant,
                "delta_mm": deviation,
                "delta": deviation,
            }
            if decision == "PASS":
                try:
                    detail_reason = (
                        _render_template(rule.pass_template, format_values)
                        if rule.pass_template
                        else _default_pass_reason(rule, input_values)
                    )
                except (KeyError, IndexError, ValueError):
                    detail_reason = _default_pass_reason(rule, input_values)
            elif decision == "FAIL":
                try:
                    detail_reason = (
                        _render_template(rule.reason_template, format_values)
                        if rule.reason_template
                        else _default_fail_reason(rule, input_values)
                    )
                except (KeyError, IndexError, ValueError):
                    detail_reason = _default_fail_reason(rule, input_values)
            else:
                detail_reason = _unknown_reason(rule, missing, reason_code)

            evaluation = RuleEvaluationDetail(
                rule_id=rule.id,
                category=rule.category,
                severity=rule.severity,
                domains=rule.domains,
                subject=rule.subject,
                title=rule.title,
                rationale=rule.rationale,
                decision=decision,
                expression=rule.expression,
                inputs=input_values,
                missing_inputs=missing,
                numeric_inputs={
                    key: number
                    for key, value in input_values.items()
                    if (number := _numeric(value)) is not None
                },
                deviation=deviation,
                deviation_unit=unit,
                standard_ref=rule.standard_ref,
                reason=detail_reason,
                reason_code=reason_code,
                reason_template=rule.reason_template,
                regeneration=rule.regeneration,
            )
            evaluations.append(evaluation)
            summary[decision] += 1
            if decision != "FAIL":
                continue
            affected.update(rule.domains)
            conflicts.append(
                ConflictRecord(
                    conflict_id=f"CF-{rule.id}",
                    rule_id=rule.id,
                    title=rule.title,
                    category=rule.category,
                    severity=rule.severity,
                    domains=rule.domains,
                    subject=rule.subject,
                    claims={
                        key: {
                            "value": claim.get("value"),
                            "unit": claim.get("unit"),
                            "baseline": claim.get("baseline"),
                            "evidence_class": claim.get("evidence_class"),
                            "statement": claim.get("statement"),
                        }
                        for key, claim in claim_records.items()
                        if key in rule.inputs
                    },
                    required_relation=rule.expression,
                    deviation=deviation,
                    deviation_unit=unit,
                    why=detail_reason,
                    standard_ref=rule.standard_ref,
                    regeneration=rule.regeneration,
                    tradeoff=rule.category == "C8_TRADEOFF_UNRESOLVED",
                )
            )

        blockers = [item for item in conflicts if item.severity == "BLOCKER" and not item.tradeoff]
        majors = [item for item in conflicts if item.severity == "MAJOR" and not item.tradeoff]
        unresolved_tradeoffs = [item for item in conflicts if item.tradeoff]
        regeneration_needed = bool(blockers or majors)
        regeneration_domains = {
            f"rerun:{domain}"
            for item in (*blockers, *majors)
            for domain in item.regeneration
            if domain in LAYER_DOMAINS
        }
        if (
            regeneration_needed
            and regeneration_domains
            and round_index < MAX_REGENERATION_ROUNDS
        ):
            decision = "REGENERATE"
        elif regeneration_needed or unresolved_tradeoffs:
            decision = "OPEN_CONFLICT"
        else:
            decision = "PASS"
        next_actions = sorted(regeneration_domains)
        all_domains = tuple(DOMAIN_PACKS)
        return RuleEngineOutcome(
            rule_version=str(self._data.get("version", "unknown")),
            evaluations=tuple(evaluations),
            conflicts=tuple(conflicts),
            summary={**summary, "BLOCKER": len(blockers), "MAJOR": len(majors)},
            decision=decision,
            next_actions=tuple(next_actions),
            affected_domains=tuple(sorted(affected)),
            unaffected_domains=tuple(domain for domain in all_domains if domain not in affected),
            evaluated_claims=dict(values),
            platform_default_inputs=tuple(platform_default_inputs),
        )


def collect_claims(state: RunState) -> list[dict[str, Any]]:
    """Flatten the structured claims emitted by layer tool agents."""

    trace = state["coverage"].get("layer_agent_trace") or {}
    tool_results = trace.get("tool_results") or {} if isinstance(trace, Mapping) else {}
    claims: list[dict[str, Any]] = []
    for domain, result in tool_results.items():
        if not isinstance(result, Mapping):
            continue
        assessment = result.get("assessment") or {}
        if not isinstance(assessment, Mapping):
            continue
        for raw in assessment.get("claims") or ():
            if not isinstance(raw, Mapping):
                continue
            claim = dict(raw)
            claim.setdefault("domain", domain)
            claims.append(claim)
    return claims


@dataclass(frozen=True)
class CheckOutcome:
    status: NodeStatus
    artifact_ref: str | None
    outcome: RuleEngineOutcome | None
    reason: str | None = None


class _CheckServiceBase:
    def __init__(
        self, *, engine: ConflictRuleEngine, artifact_store: ArtifactStore, artifact_kind: str
    ) -> None:
        self._engine = engine
        self._artifacts = artifact_store
        self._artifact_kind = artifact_kind

    async def _run(self, state: RunState) -> CheckOutcome:
        claims = collect_claims(state)
        if not claims:
            return CheckOutcome(
                NodeStatus.BLOCKED, None, None, "No structured layer claims are available."
            )
        claims, platform_defaults = complete_key_metric_claims(claims)
        coverage = state["coverage"]
        round_index = int(coverage.get("conflict_round") or 0)
        outcome = self._engine.evaluate(
            claims,
            premises=coverage.get("premises") if isinstance(coverage.get("premises"), Mapping) else None,
            vehicle_class=str(coverage.get("vehicle_class") or "sedan"),
            variant=str(coverage.get("variant") or "progressive"),
            round_index=round_index,
            platform_default_inputs=platform_defaults,
        )
        payload: dict[str, Any] = {
            "artifact_kind": self._artifact_kind,
            "run_id": state["run_id"],
            "project_id": coverage.get("project_id"),
            "concept_id": coverage.get("concept_id"),
            "brief_version": state["brief_version"],
            "context_manifest_hash": state["context_manifest_hash"],
            "round": round_index,
            "report": outcome.model_dump(mode="json"),
        }
        return CheckOutcome(
            NodeStatus.SUPPORTED, await self._artifacts.put_json(payload), outcome
        )


class ConflictCheckService(_CheckServiceBase):
    def __init__(self, *, engine: ConflictRuleEngine, artifact_store: ArtifactStore) -> None:
        super().__init__(
            engine=engine, artifact_store=artifact_store, artifact_kind="conflict_report"
        )

    async def evaluate(self, state: RunState) -> CheckOutcome:
        return await self._run(state)


class RuleCheckService(_CheckServiceBase):
    def __init__(self, *, engine: ConflictRuleEngine, artifact_store: ArtifactStore) -> None:
        super().__init__(
            engine=engine, artifact_store=artifact_store, artifact_kind="rule_check_report"
        )

    async def evaluate(self, state: RunState) -> CheckOutcome:
        return await self._run(state)


def _regeneration_targets(outcome: RuleEngineOutcome) -> tuple[str, ...]:
    targets = {action.partition(":")[2] for action in outcome.next_actions}
    return tuple(sorted(domain for domain in targets if domain in LAYER_DOMAINS))


def _conflict_feedback(
    outcome: RuleEngineOutcome,
) -> dict[str, list[dict[str, Any]]]:
    feedback: dict[str, list[dict[str, Any]]] = {}
    for conflict in outcome.conflicts:
        if conflict.tradeoff:
            continue
        for domain, directive in conflict.regeneration.items():
            if domain not in LAYER_DOMAINS:
                continue
            feedback.setdefault(domain, []).append(
                {
                    "conflict_id": conflict.conflict_id,
                    "rule_id": conflict.rule_id,
                    "title": conflict.title,
                    "severity": conflict.severity,
                    "subject": conflict.subject,
                    "required_relation": conflict.required_relation,
                    "current_claims": conflict.claims,
                    "deviation": conflict.deviation,
                    "deviation_unit": conflict.deviation_unit,
                    "why": conflict.why,
                    "directive": directive,
                }
            )
    return feedback


def make_conflict_check_node(service: ConflictCheckService):
    async def conflict_check_node(state: RunState) -> dict[str, Any]:
        result = await service.evaluate(state)
        if result.outcome is None:
            return {
                "node_status": {"conflict_check": result.status},
                "coverage": {
                    "conflict_error": result.reason,
                    "conflict_decision": "BLOCKED",
                    "conflict_regeneration_requested": False,
                    "conflict_targets": (),
                    "conflict_feedback": {},
                },
            }
        outcome = result.outcome
        targets = _regeneration_targets(outcome)
        decision = outcome.decision
        if decision == "REGENERATE" and not targets:
            decision = "OPEN_CONFLICT"
        regeneration = decision == "REGENERATE"
        round_index = int(state["coverage"].get("conflict_round") or 0)
        feedback = _conflict_feedback(outcome)
        coverage: dict[str, Any] = {
            "conflict_report_ref": result.artifact_ref,
            "conflict_decision": decision,
            "conflict_round": round_index + 1 if regeneration else round_index,
            "conflict_regeneration_requested": regeneration,
            "conflict_targets": targets if regeneration else (),
            "conflict_feedback": feedback,
            "conflict_summary": outcome.summary,
            "conflict_next_actions": outcome.next_actions,
        }
        if regeneration:
            coverage["conflict_regeneration_feedback"] = feedback
            coverage["conflict_regeneration_round"] = round_index + 1
        return {
            "node_status": {"conflict_check": result.status},
            "result_ids": [result.artifact_ref] if result.artifact_ref else [],
            "coverage": coverage,
        }

    return conflict_check_node


def make_rule_check_node(service: RuleCheckService):
    async def rule_check_node(state: RunState) -> dict[str, Any]:
        result = await service.evaluate(state)
        coverage: dict[str, Any] = {"user_tool_request": None}
        if result.outcome is None:
            coverage["rule_check_error"] = result.reason
            return {
                "node_status": {"rule_check": result.status},
                "coverage": coverage,
            }
        outcome = result.outcome
        coverage.update(
            {
                "rule_check_report_ref": result.artifact_ref,
                "rule_check_decision": outcome.decision,
                "rule_check_summary": outcome.summary,
                "rule_check_conflicts": len(outcome.conflicts),
            }
        )
        return {
            "node_status": {"rule_check": result.status},
            "result_ids": [result.artifact_ref] if result.artifact_ref else [],
            "coverage": coverage,
        }

    return rule_check_node
