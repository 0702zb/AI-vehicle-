"""Local web demo server for the multi-concept LangGraph orchestrator.

Runs the deterministic orchestrator (Send fan-out -> per-concept chain ->
human interrupt) with real agents configured in .env. A mock fallback is
available via WEB_DEMO_MOCK=1 for offline use.

Run:  python web_demo.py
Open: http://localhost:8000
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

WEB_DIR = ROOT / "web"
USE_MOCK = os.environ.get("WEB_DEMO_MOCK", "").strip().lower() in {"1", "true", "yes"}

# Multi-concept orchestrator sessions: thread_id -> compiled graph
_ORCHESTRATOR_GRAPHS: dict[str, Any] = {}

# New sequential flow sessions: thread_id -> {graph, store, manifest, config}
_NEW_FLOW_SESSIONS: dict[str, dict[str, Any]] = {}
NEW_FLOW_ARTIFACT_DIR = ROOT / "web_newflow_artifacts"


def _mock_property_adapter():
    """Offline property model double grounded in the request's own task_input.

    The basis has to be verbatim text the property agent trusts (concept,
    directive or impact description), so it is read from the request instead of
    being hardcoded in a fixture.
    """
    from concept_platform.agents import ProviderResponse
    from concept_platform.property_agent import DEFAULT_MODEL_VERSION

    class _Adapter:
        async def complete(self, request):
            task_input = request.task_input
            context = request.task_context
            property_id = str(task_input["property_id"])
            layers = task_input.get("layer_assessments", ())
            impacts = [impact for layer in layers for impact in layer.get("property_impacts", ())]
            basis = (
                [str(impacts[0]["description"])]
                if impacts
                else [str(task_input["concept"])[:40]]
            )
            domains = [str(layer["layer_id"]) for layer in layers if layer.get("layer_id")]
            payload = {
                "project_id": context["project_id"],
                "concept_id": context["concept_id"],
                "concept_version": context["concept_version"],
                "context_manifest_hash": context["context_manifest_hash"],
                "status": "assumption",
                "summary": f"{property_id} 离线 mock 评估。",
                "aggregation_summary": f"{property_id} 仅有离线 mock 依据，未接入真实模型。",
                "target_comparison": "未提供注册目标，不能判定达标。",
                "rubric_result": "CONDITIONAL",
                "confidence": "LOW",
                "properties": [
                    {
                        "property_id": f"mock-{property_id}",
                        "name": f"{property_id} 综合评估",
                        "status": "assumption",
                        "source_domains": domains,
                        "basis": basis,
                        "rationale": "离线 mock 推导，仅供链路演示。",
                        "validation_items": ["等待真实模型与确定性数据替换。"],
                    }
                ],
            }
            return ProviderResponse(
                structured_output=payload, model_version=DEFAULT_MODEL_VERSION
            )

    return _Adapter()


def _newflow_mock_overrides(store, manifest: str, idea_budget: int):
    from concept_platform.agents import MockProvider, ProviderResponse
    from concept_platform.concept_briefing import (
        DESCRIPTION_AGENT_ID,
        IDEA_AGENT_ID,
        ConceptDescription,
        DescriptionInput,
        IdeaInput,
        IdeaProposal,
        DescriptionService,
        IdeaService,
        make_description_confirmation_node,
        make_description_node,
        make_idea_node,
        make_idea_selection_node,
    )
    from concept_platform.demo_reality import build_demo_reality_check_node
    from concept_platform.graph import make_user_review_node
    from concept_platform.layer_agents import create_layer_agent_node
    from concept_platform.property_agent import (
        DEFAULT_PROPERTY_IDS,
        create_property_agents_node,
        create_property_nodes,
    )
    from concept_platform.property_checks import PropertyCheckService, make_property_check_node
    from concept_platform.rule_checks import (
        ConflictCheckService,
        ConflictRuleEngine,
        RuleCheckService,
        make_conflict_check_node,
        make_rule_check_node,
    )
    from demo_fixtures import (
        DOMAINS,
        StubRAG,
        base_proposal,
        description_payload,
        domain_output,
        executor,
        one_idea,
        router_output,
    )

    project_id = "web-project"
    concept_id = "web-concept"

    def scoped(payload: dict[str, Any]) -> dict[str, Any]:
        value = dict(payload)
        value.update(
            project_id=project_id,
            concept_id=concept_id,
            concept_version="brief-v1",
            context_manifest_hash=manifest,
        )
        return value

    class FiveIdeaAdapter:
        async def complete(self, request):
            payload = {
                **base_proposal(),
                "description_ref": request.task_input["description_ref"],
                "description_version": request.task_input["description_version"],
                "ideas": [one_idea(f"idea-{i + 1}") for i in range(idea_budget)],
            }
            for key in ("project_id", "concept_id", "concept_version", "context_manifest_hash"):
                payload[key] = request.task_context[key]
            return ProviderResponse(structured_output=payload, model_version="mock-v1")

    description_service = DescriptionService(
        executor=executor(
            DESCRIPTION_AGENT_ID, "description-v1", DescriptionInput,
            ConceptDescription, scoped(description_payload()),
        ),
        artifact_store=store, rag=StubRAG(manifest, "web-project"),
        agent_id=DESCRIPTION_AGENT_ID, agent_version="description-v1",
    )
    idea_service = IdeaService(
        executor=executor(
            IDEA_AGENT_ID, "idea-v1", IdeaInput, IdeaProposal,
            adapter=FiveIdeaAdapter(),
        ),
        artifact_store=store,
        agent_id=IDEA_AGENT_ID, agent_version="idea-v1",
        idea_budget=idea_budget,
    )
    # Wave order: body+ee, cabin, powertrain, chassis, adas. The router is not
    # called again on regeneration; body and chassis are re-run in that order.
    wave_order = ("body", "ee", "cabin", "powertrain", "chassis", "adas")
    responses = [ProviderResponse(structured_output=scoped(router_output()), model_version="mock-v1")]
    responses.extend(
        ProviderResponse(
            structured_output=scoped(domain_output(domain)), model_version="mock-v1"
        )
        for domain in wave_order
    )
    responses.append(
        ProviderResponse(
            structured_output=scoped(domain_output("body", 2900)), model_version="mock-v1"
        )
    )
    responses.append(
        ProviderResponse(
            structured_output=scoped(domain_output("chassis", 2900)), model_version="mock-v1"
        )
    )
    property_nodes = create_property_nodes(
        adapter=_mock_property_adapter(), property_ids=DEFAULT_PROPERTY_IDS
    )
    return {
        "description_agent": make_description_node(description_service),
        "description_confirmation": make_description_confirmation_node(description_service),
        "idea_agent": make_idea_node(idea_service),
        "idea_selection": make_idea_selection_node(idea_service),
        "layer_agent": create_layer_agent_node(
            adapter=MockProvider(responses), model_version="mock-v1"
        ),
        "conflict_check": make_conflict_check_node(
            ConflictCheckService(engine=ConflictRuleEngine.from_file(), artifact_store=store)
        ),
        "property_agent": create_property_agents_node(property_nodes=property_nodes),
        "reality_check": build_demo_reality_check_node(),
        "user_review": make_user_review_node(),
        "property_check": make_property_check_node(
            PropertyCheckService(
                artifact_store=store,
                property_nodes=property_nodes,
                property_ids=DEFAULT_PROPERTY_IDS,
            )
        ),
        "rule_check": make_rule_check_node(
            RuleCheckService(engine=ConflictRuleEngine.from_file(), artifact_store=store)
        ),
    }


def _build_newflow_graph(store, manifest: str, idea_budget: int):
    from langgraph.checkpoint.memory import InMemorySaver
    from concept_platform.graph import build_graph

    if USE_MOCK:
        overrides = _newflow_mock_overrides(store, manifest, idea_budget)
    else:
        from concept_platform.real_flow import build_real_overrides

        overrides = build_real_overrides(
            artifact_store=store,
            context_manifest_hash=manifest,
            project_id="web-project",
            idea_budget=idea_budget,
        )
    return build_graph(checkpointer=InMemorySaver(), node_overrides=overrides)


DOMAIN_ORDER = ("body", "cabin", "chassis", "powertrain", "adas", "ee")

CORE_REPORT_SUBJECTS = (
    "body.wheelbase_mm",
    "body.overall_width_mm",
    "body.overall_height_mm",
    "body.min_ground_clearance_mm_gvw",
    "cabin.h30_mm",
    "cabin.h61_mm",
    "cabin.luggage_volume_l",
    "powertrain.drive_peak_power_kw",
    "powertrain.energy_usable_kwh",
    "powertrain.energy_consumption_kwh_100km",
    "powertrain.hv_platform_v",
    "adas.automation_level",
)

EVIDENCE_LABELS = {
    "VERIFIED": "已核实",
    "INFERRED": "推断",
    "ASSUMED": "假设",
    "PLATFORM_DEFAULT": "平台兜底",
    "DERIVED": "推算",
    "UNKNOWN": "未知",
}

REPORT_HERO = {"url": "/assets/report/hero.jpg", "caption": "整车外观示意（概念图占位）"}
REPORT_GALLERY = [
    {"url": "/assets/report/interior.jpg", "caption": "座舱布置示意（概念图占位）"},
    {"url": "/assets/report/battery.jpg", "caption": "电池包布置示意（概念图占位）"},
]


def _clip_text(text: Any, limit: int = 240) -> str:
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    cut = value[:limit]
    for separator in ("。", "；", ". ", "\n"):
        index = cut.rfind(separator)
        if index >= limit // 2:
            return cut[: index + len(separator)].rstrip() + "…"
    return cut.rstrip() + "…"


def _display_value(value: Any) -> Any:
    if isinstance(value, bool):
        return "是" if value else "否"
    return value


def _metric_analysis(layer_trace: dict[str, Any], conflict_report: dict[str, Any] | None) -> dict[str, Any]:
    from concept_platform.key_metrics import (
        coerce_scalar,
        key_metric_inputs_by_domain,
        metric_payload,
        metrics_by_domain,
        subject_labels,
    )

    labels = subject_labels()
    metric_table = {
        metric.subject: metric for group in metrics_by_domain().values() for metric in group
    }
    required_subjects = {
        name for names in key_metric_inputs_by_domain().values() for name in names
    }
    declared_claims: dict[str, dict[str, Any]] = {}
    platform_defaults: list[str] = []
    claims_read = 0
    for tool_result in (layer_trace.get("tool_results") or {}).values():
        if not isinstance(tool_result, dict):
            continue
        domain_claims = (tool_result.get("assessment") or {}).get("claims") or ()
        claims_read += len(domain_claims)
        for name in tool_result.get("platform_default_claims") or ():
            platform_defaults.append(str(name))
        for item in domain_claims:
            if not isinstance(item, dict):
                continue
            subject = str(item.get("subject") or "")
            if subject and item.get("value") is not None:
                declared_claims.setdefault(subject, item)
    for name in (conflict_report or {}).get("platform_default_inputs") or ():
        platform_defaults.append(str(name))
    for name in dict.fromkeys(platform_defaults):
        if name in declared_claims:
            continue
        metric = metric_table.get(name)
        if metric is None:
            continue
        declared_claims[name] = {
            "domain": metric.domain,
            "subject": name,
            "value": metric.fallback,
            "unit": metric.unit,
            "evidence_class": "PLATFORM_DEFAULT",
            "confidence": "LOW",
            "statement": "没有领域声明具体值，平台按 KPI 标准经验中值参与数值校核；需领域/DRE 确认。",
        }
    key_metrics = metric_payload(declared_claims)
    concrete_subjects = {
        subject
        for subject, claim in declared_claims.items()
        if coerce_scalar(claim.get("value")) is not None
    }
    derived_range_km = None
    usable = coerce_scalar(
        declared_claims.get("powertrain.energy_usable_kwh", {}).get("value")
    )
    consumption = coerce_scalar(
        declared_claims.get("powertrain.energy_consumption_kwh_100km", {}).get("value")
    )
    if isinstance(usable, (int, float)) and isinstance(consumption, (int, float)) and consumption > 0:
        derived_range_km = round(usable / consumption * 100)
        key_metrics.append(
            {
                "domain": "powertrain",
                "subject": "powertrain.estimated_range_km",
                "name": "CLTC 推算续驶（工具前估算）",
                "unit": "km",
                "kind": "derived",
                "value": derived_range_km,
                "declared": True,
                "evidence_class": "DERIVED",
                "confidence": "LOW",
                "statement": "由可用能量 ÷ 综合能耗推算，仅用于概念阶段量级展示。",
                "rules": [],
            }
        )
    return {
        "labels": labels,
        "key_metrics": key_metrics,
        "derived_range_km": derived_range_km,
        "claims_read": claims_read,
        "required_subjects": required_subjects,
        "concrete_subjects": concrete_subjects,
        "platform_default_names": list(dict.fromkeys(platform_defaults)),
    }


async def _load_run_material(result: dict[str, Any], session: dict[str, Any]) -> dict[str, Any]:
    store = session["store"]
    coverage = result.get("coverage") or {}

    async def load(ref: str | None) -> dict[str, Any] | None:
        if not ref:
            return None
        try:
            return await store.get_json(ref)
        except Exception:
            return None

    description = await load(coverage.get("description_ref"))
    ideas = []
    for ref in coverage.get("idea_refs") or ():
        loaded = await load(ref)
        if loaded:
            ideas.append(loaded)
    conflict = await load(coverage.get("conflict_report_ref"))
    conflict_report = conflict.get("report") if conflict else None
    layer_trace = coverage.get("layer_agent_trace") or {}
    return {
        "coverage": coverage,
        "description": description,
        "ideas": [item.get("idea") for item in ideas if item],
        "selected_idea": coverage.get("selected_idea") or {},
        "layer_trace": layer_trace,
        "conflict_report": conflict_report,
        "conflict_round": (conflict or {}).get("round"),
        "regenerated_domains": [
            str(domain) for domain in layer_trace.get("regeneration_targets") or ()
        ],
        "metric": _metric_analysis(layer_trace, conflict_report),
    }


def _regen_reason_notes(items: Any) -> list[str]:
    notes: list[str] = []
    for item in items if isinstance(items, list) else ():
        if not isinstance(item, dict):
            continue
        why = str(item.get("why") or item.get("title") or "").strip()
        directive = str(item.get("directive") or "").strip()
        if why and directive:
            notes.append(f"{why}（修正要求：{directive}）")
        elif why:
            notes.append(why)
    return notes


def _domain_results(
    layer_trace: dict[str, Any],
    regenerated_domains: list[str] | tuple[str, ...],
    regen_feedback: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    from concept_platform.key_metrics import domain_labels, subject_labels

    labels = subject_labels()
    domains = domain_labels()
    tool_results = (layer_trace or {}).get("tool_results") or {}
    rows: list[dict[str, Any]] = []
    for domain in DOMAIN_ORDER:
        result = tool_results.get(domain)
        if not isinstance(result, dict):
            continue
        assessment = result.get("assessment") or {}
        claims = []
        for claim in assessment.get("claims") or ():
            if not isinstance(claim, dict):
                continue
            subject = str(claim.get("subject") or "")
            claims.append(
                {
                    "subject": subject,
                    "name": labels.get(subject, subject),
                    "value": _display_value(claim.get("value")),
                    "unit": claim.get("unit") or "",
                    "evidence_class": claim.get("evidence_class"),
                    "upstream": subject.startswith("upstream:"),
                }
            )
        rows.append(
            {
                "domain": domain,
                "name": domains.get(domain, domain),
                "status": result.get("status"),
                "summary": str(assessment.get("summary") or result.get("error") or "").strip(),
                "claims": claims,
                "platform_default_claims": [
                    labels.get(str(name), str(name))
                    for name in result.get("platform_default_claims") or ()
                ],
                "missing_key_metrics": [
                    labels.get(str(name), str(name))
                    for name in result.get("missing_key_metrics") or ()
                ],
                "contract_repair_attempts": result.get("contract_repair_attempts") or 0,
                "regenerated": domain in regenerated_domains,
                "regeneration_reasons": _regen_reason_notes(
                    (regen_feedback or {}).get(domain)
                ),
            }
        )
    return rows


def _conflict_view(material: dict[str, Any]) -> dict[str, Any] | None:
    from concept_platform.key_metrics import domain_labels, subject_labels

    labels = subject_labels()
    domains = domain_labels()
    conflict_report = material.get("conflict_report")
    if not conflict_report:
        return None
    evaluations = conflict_report.get("evaluations") or ()
    unknown_evaluations = [item for item in evaluations if item.get("decision") == "UNKNOWN"]
    missing_all = sorted(
        {
            name
            for item in unknown_evaluations
            for name in item.get("missing_inputs") or ()
        }
    )
    missing_by_domain: dict[str, int] = {}
    for name in missing_all:
        prefix = name.partition(".")[0]
        missing_by_domain[prefix] = missing_by_domain.get(prefix, 0) + 1
    metric = material["metric"]
    return {
        "decision": conflict_report.get("decision"),
        "round": material.get("conflict_round"),
        "rule_count": len(evaluations),
        "summary": conflict_report.get("summary"),
        "next_actions": conflict_report.get("next_actions"),
        "affected_domains": [
            domains.get(str(item), str(item))
            for item in conflict_report.get("affected_domains") or ()
        ],
        "unaffected_domains": [
            domains.get(str(item), str(item))
            for item in conflict_report.get("unaffected_domains") or ()
        ],
        "conflicts": conflict_report.get("conflicts") or [],
        "material_evaluations": [
            {**item, "domains": [domains.get(str(d), str(d)) for d in item.get("domains") or ()]}
            for item in evaluations
            if item.get("decision") == "PASS"
        ],
        "unknown_count": (conflict_report.get("summary") or {}).get(
            "UNKNOWN", len(unknown_evaluations)
        ),
        "claims_read": metric["claims_read"],
        "kpi_required": len(metric["required_subjects"]),
        "kpi_declared": len(metric["required_subjects"] & metric["concrete_subjects"]),
        "missing_inputs": [labels.get(name, name) for name in missing_all[:8]],
        "missing_by_domain": {
            domains.get(prefix, prefix): count for prefix, count in missing_by_domain.items()
        },
        "sample_unknowns": [
            {
                "rule_id": item.get("rule_id"),
                "title": item.get("title") or item.get("subject"),
                "reason": item.get("reason"),
                "missing_inputs": [
                    labels.get(name, name) for name in (item.get("missing_inputs") or ())[:3]
                ],
            }
            for item in unknown_evaluations[:6]
        ],
        "regeneration": {
            "rounds": material.get("conflict_round") or 0,
            "targets": [domains.get(str(d), str(d)) for d in material.get("regenerated_domains") or ()],
            "trigger_round": material["coverage"].get("conflict_regeneration_round"),
        },
    }


async def _newflow_payload(result: dict[str, Any], session: dict[str, Any]) -> dict[str, Any]:
    from concept_platform.key_metrics import domain_labels
    from concept_platform.presentation import build_cost_view

    material = await _load_run_material(result, session)
    metric = material["metric"]
    coverage = material["coverage"]
    conflict = _conflict_view(material)
    domain_results = _domain_results(
        material["layer_trace"],
        material["regenerated_domains"],
        coverage.get("conflict_regeneration_feedback"),
    )
    decision = (conflict or {}).get("decision")
    interrupts = result.get("__interrupt__") or ()
    interrupt_value = interrupts[0].value if interrupts else None
    return {
        "mode": "mock" if USE_MOCK else "real",
        "thread_id": session["thread_id"],
        "kind": interrupt_value.get("kind") if interrupt_value else None,
        "options": (
            [{"idea_ref": item["idea_ref"], "idea_id": item["idea_id"], "title": item["title"]}
             for item in interrupt_value.get("ideas", ())]
            if interrupt_value and interrupt_value.get("kind") == "idea_selection"
            else []
        ),
        "node_status": {
            key: value.value if hasattr(value, "value") else str(value)
            for key, value in (result.get("node_status") or {}).items()
        },
        "description": (material["description"] or {}).get("document"),
        "description_ref": coverage.get("description_ref"),
        "ideas": material["ideas"],
        "selected_idea": material["selected_idea"] or None,
        "domain_results": domain_results,
        "gate": {
            "passed": decision == "PASS",
            "decision": decision,
            "rounds": (conflict or {}).get("regeneration", {}).get("rounds", 0),
            "max_rounds": 2,
            "regenerated_domains": (conflict or {}).get("regeneration", {}).get("targets", []),
        },
        "layer_trace": material["layer_trace"],
        "key_metrics": metric["key_metrics"],
        "derived_range_km": metric["derived_range_km"],
        "subject_labels": metric["labels"],
        "domain_labels": domain_labels(),
        "platform_default_claims": [
            metric["labels"].get(name, name) for name in metric["platform_default_names"]
        ],
        "conflict": conflict,
        "cost": build_cost_view({"coverage": coverage}),
        "artifact_dir": str(NEW_FLOW_ARTIFACT_DIR),
        "error": coverage.get("description_error") or coverage.get("idea_error"),
    }


def _build_concept_report(
    material: dict[str, Any], license_result: dict[str, Any] | None
) -> dict[str, Any]:
    from concept_platform.key_metrics import domain_labels

    coverage = material["coverage"]
    doc = (material["description"] or {}).get("document") or {}
    idea = material["selected_idea"] or {}
    trace = material["layer_trace"]
    conflict_report = material["conflict_report"] or {}
    metric = material["metric"]
    domains = domain_labels()
    regenerated = set(material["regenerated_domains"])
    domain_rows = []
    for row in _domain_results(trace, material["regenerated_domains"]):
        highlights = [
            {
                "name": claim["name"],
                "value": claim["value"],
                "unit": claim["unit"],
                "evidence": EVIDENCE_LABELS.get(str(claim["evidence_class"]), claim["evidence_class"]),
            }
            for claim in row["claims"]
            if not claim["upstream"] and claim["value"] is not None
        ][:3]
        domain_rows.append(
            {
                "domain": row["domain"],
                "name": row["name"],
                "status": row["status"],
                "summary": _clip_text(row["summary"], 200),
                "highlights": highlights,
                "platform_defaults": len(row["platform_default_claims"]),
                "regenerated": row["domain"] in regenerated,
            }
        )
    metric_rows = [
        {
            "name": row["name"],
            "value": row["value"],
            "unit": "" if row["unit"] in ("", "-") else row["unit"],
            "evidence": EVIDENCE_LABELS.get(str(row["evidence_class"]), row["evidence_class"]),
        }
        for row in metric["key_metrics"]
        if row["subject"] in CORE_REPORT_SUBJECTS and row["declared"]
    ]
    if metric["derived_range_km"] is not None:
        metric_rows.append(
            {
                "name": "CLTC 推算续驶",
                "value": metric["derived_range_km"],
                "unit": "km",
                "evidence": "推算",
            }
        )
    summary = conflict_report.get("summary") or {}
    decision = conflict_report.get("decision")
    decision_text = {
        "PASS": "通过",
        "OPEN_CONFLICT": "存在未决冲突",
        "BLOCKED": "无法校核",
    }.get(decision, decision or "未校核")
    conflicts = [
        {
            "rule_id": item.get("rule_id"),
            "title": item.get("title"),
            "severity": item.get("severity"),
            "domains": [domains.get(str(d), str(d)) for d in item.get("domains") or ()],
            "reason": item.get("why"),
        }
        for item in conflict_report.get("conflicts") or ()
    ]
    rounds = material.get("conflict_round") or 0
    abstract = (
        f"基于「{idea.get('title') or doc.get('document_title') or '概念方案'}」，"
        f"{len(domain_rows)} 个领域子 Agent 给出概念级架构与 {len(metric_rows)} 项核心指标；"
        f"整车 {len(conflict_report.get('evaluations') or ())} 条跨域规则完成校核"
        f"（定向再生 {rounds} 次），结论：{decision_text}。"
    )
    license_summary = None
    if license_result:
        license_summary = {
            "version": license_result.get("version"),
            "passed": license_result.get("passed"),
            "summary": license_result.get("summary"),
            "exceptions": [
                {
                    "rule_id": item.get("rule_id"),
                    "title": item.get("title"),
                    "decision": item.get("decision"),
                    "reason": item.get("reason"),
                }
                for item in license_result.get("checks") or ()
                if item.get("decision") != "PASS"
            ][:4],
        }
    return {
        "title": idea.get("title") or doc.get("document_title") or "概念设计报告",
        "subtitle": "概念阶段整车方案精华报告",
        "generated_at": time.strftime("%Y-%m-%d %H:%M"),
        "idea_id": coverage.get("selected_idea_id") or idea.get("idea_id"),
        "abstract": abstract,
        "hero_image": REPORT_HERO,
        "gallery": REPORT_GALLERY,
        "overview": {
            "positioning": _clip_text(doc.get("positioning"), 260),
            "design_thesis": _clip_text(doc.get("design_thesis"), 320),
        },
        "concept": {
            "title": idea.get("title"),
            "principle": _clip_text(idea.get("design_principle"), 260),
            "differentiators": list(idea.get("differentiators") or [])[:4],
            "benefits": list(idea.get("benefits") or [])[:4],
            "tradeoffs": list(idea.get("tradeoffs") or [])[:4],
            "risks": list(idea.get("risks") or [])[:4],
        },
        "domains": domain_rows,
        "metrics": metric_rows,
        "conflict": {
            "decision": decision,
            "decision_text": decision_text,
            "rounds": rounds,
            "max_rounds": 2,
            "summary": summary,
            "rule_count": len(conflict_report.get("evaluations") or ()),
            "conflicts": conflicts,
            "affected_domains": [
                domains.get(str(item), str(item))
                for item in conflict_report.get("affected_domains") or ()
            ],
            "regenerated_domains": [
                domains.get(str(item), str(item)) for item in regenerated
            ],
        },
        "license": license_summary,
        "risks": {
            "items": list(idea.get("risks") or [])[:6],
            "platform_defaults": [
                metric["labels"].get(name, name)
                for name in metric["platform_default_names"]
            ][:12],
        },
    }


def _handle_newflow(self, path: str) -> None:
    from langgraph.types import Command

    try:
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        if path == "/api/newflow/start":
            text = str(payload.get("text") or "").strip()
            if not text:
                self._send_json(400, {"error": "text is required"})
                return
            budget = max(2, min(8, int(payload.get("idea_budget", 5))))
            thread_id = f"newflow-{int(time.time() * 1000)}"
            manifest = f"sha256:web-{thread_id}"
            from concept_platform.artifacts import LocalArtifactStore

            store = LocalArtifactStore(NEW_FLOW_ARTIFACT_DIR)
            graph = _build_newflow_graph(store, manifest, budget)
            config = {"configurable": {"thread_id": thread_id}}
            session = {
                "graph": graph, "store": store, "config": config, "thread_id": thread_id
            }
            _NEW_FLOW_SESSIONS[thread_id] = session
            from concept_platform.state import RunState

            initial: RunState = {
                "run_id": thread_id,
                "brief_version": "brief-v1",
                "context_manifest_hash": manifest,
                "node_status": {},
                "coverage": {
                    "project_id": "web-project",
                    "concept_id": "web-concept",
                    "user_input": text,
                    "vehicle_class": "suv",
                    "variant": "progressive",
                },
                "result_ids": [],
                "approval_version": None,
                "pending_writes": [],
            }
            result = asyncio.run(graph.ainvoke(initial, config))
            session["last_result"] = result
            self._send_json(200, asyncio.run(_newflow_payload(result, session)))
            return

        thread_id = str(payload.get("thread_id") or "")
        session = _NEW_FLOW_SESSIONS.get(thread_id)
        if session is None:
            self._send_json(404, {"error": "Unknown thread_id"})
            return

        if path in ("/api/newflow/report", "/api/newflow/license"):
            result = session.get("last_result")
            if result is None:
                self._send_json(409, {"error": "该会话还没有运行结果。"})
                return
            coverage = result.get("coverage") or {}
            decision = coverage.get("conflict_decision")
            if decision != "PASS":
                self._send_json(
                    409,
                    {
                        "error": (
                            f"整车校核未通过（{decision or '未校核'}），"
                            "请先解决冲突后重新运行。"
                        )
                    },
                )
                return
            if path.endswith("/license"):
                from concept_platform.license_checks import evaluate_license
                from concept_platform.rule_checks import collect_claims

                claims = collect_claims(result)
                if not claims:
                    self._send_json(409, {"error": "缺少领域声明，无法进行 License 校对。"})
                    return
                license_result = evaluate_license(
                    claims,
                    vehicle_class=str(coverage.get("vehicle_class") or "sedan"),
                    variant=str(coverage.get("variant") or "progressive"),
                )
                session["license_result"] = license_result
                self._send_json(200, license_result)
                return
            material = asyncio.run(_load_run_material(result, session))
            self._send_json(
                200, _build_concept_report(material, session.get("license_result"))
            )
            return

        resume = payload.get("resume")
        if not isinstance(resume, dict):
            self._send_json(400, {"error": "resume object is required"})
            return
        result = asyncio.run(
            session["graph"].ainvoke(Command(resume=resume), session["config"])
        )
        session["last_result"] = result
        self._send_json(200, asyncio.run(_newflow_payload(result, session)))
    except Exception as exc:
        import traceback

        traceback.print_exc()
        self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"[:600]})


def _wrap_studio_agent(node, node_key: str, base: dict[str, Any], coverage_fn):
    """Adapt a studio node to the orchestrator contract: read state, write state."""
    async def run(state):
        patch = await node({
            "run_id": base["run_id"],
            "brief_version": state["brief_version"],
            "context_manifest_hash": state["context_manifest_hash"],
            "node_status": {},
            "coverage": coverage_fn(state),
            "result_ids": [], "approval_version": None, "pending_writes": [],
        })
        return {
            "status": patch["node_status"][node_key],
            "result_ids": patch.get("result_ids", []),
            "coverage": patch.get("coverage", {}),
        }
    return run


def _build_orchestrator():
    """Build the 5-concept orchestrator with real agents, or mocks for offline use."""
    from langgraph.checkpoint.memory import InMemorySaver
    from concept_platform.concept_orchestrator import build_concept_orchestrator
    from concept_platform.state import NodeStatus

    if USE_MOCK:
        def agent(name):
            async def run(state):
                return {"status": NodeStatus.SUPPORTED,
                        "result_ids": [f"mock:{name}:{state['concept_id']}"]}
            return run

        layer, prop, reality = (agent("layer"), agent("property"), agent("reality"))
        conflict = agent("conflict")
    else:
        from concept_platform.artifacts import LocalArtifactStore
        from concept_platform.runtime_config import _layer_adapter, _property_adapter
        from concept_platform.layer_agents import create_layer_agent_node
        from concept_platform.property_agent import (
            DEFAULT_PROPERTY_IDS,
            create_property_agents_node,
        )
        from concept_platform.demo_reality import build_demo_reality_check_node
        from concept_platform.rule_checks import (
            ConflictCheckService,
            ConflictRuleEngine,
            make_conflict_check_node,
        )

        base = _default_state()
        layer_node = create_layer_agent_node(
            adapter=_layer_adapter(), claim_contract_repair=True
        )
        prop_node = create_property_agents_node(
            adapter=_property_adapter(), property_ids=DEFAULT_PROPERTY_IDS
        )
        reality_node = build_demo_reality_check_node()
        conflict_node = make_conflict_check_node(
            ConflictCheckService(
                engine=ConflictRuleEngine.from_file(),
                artifact_store=LocalArtifactStore(ROOT / "web_demo_artifacts"),
            )
        )

        layer = _wrap_studio_agent(
            layer_node, "layer_agent", base,
            lambda state: {
                **dict(state.get("coverage") or {}),
                "selected_concept": state["text"],
                "errors": [],
            },
        )
        # Conflict and property read prior stage output from state.coverage.
        conflict = _wrap_studio_agent(
            conflict_node, "conflict_check", base,
            lambda state: dict(state.get("coverage") or {}),
        )
        prop = _wrap_studio_agent(
            prop_node, "property_agent", base,
            lambda state: dict(state.get("coverage") or {}),
        )
        reality = _wrap_studio_agent(reality_node, "reality_check", base, lambda state: {})

    return build_concept_orchestrator(
        layer_agent=layer, property_agent=prop, reality_agent=reality,
        conflict_agent=conflict,
        checkpointer=InMemorySaver(),
    )


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "value") and hasattr(value, "__str__") and type(value).__module__ != "builtins":
        return value.value if isinstance(getattr(value, "value"), str) else str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _default_state() -> dict[str, Any]:
    """Load the demo state only to reuse its run_id when adapting studio nodes."""
    state = json.loads((ROOT / "studio_input.json").read_text(encoding="utf-8"))
    state.setdefault("run_id", "orch-run")
    return state


class DemoHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[web-demo] {self.address_string()} - {fmt % args}")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: Any) -> None:
        self._send(
            status,
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def _send_asset(self, path: str) -> None:
        target = (WEB_DIR / path.lstrip("/")).resolve()
        web_root = WEB_DIR.resolve()
        if web_root not in target.parents or not target.is_file():
            self._send_json(404, {"error": "not found"})
            return
        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self._send(200, target.read_bytes(), content_type)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, (WEB_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/new_flow":
            self._send(200, (WEB_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif path.startswith("/assets/"):
            self._send_asset(path)
        elif path == "/api/llm-check":
            self._handle_llm_check()
        elif path == "/api/orchestrator/info":
            self._send_json(200, {
                "mock": USE_MOCK,
                "node_order": [
                    "layer_agent",
                    "conflict_check",
                    "property_agent",
                    "reality_check",
                ],
                "selection": "post_evaluation_human_gate",
                "capabilities": [
                    "Send fan-out",
                    "reducer aggregation",
                    "targeted conflict regeneration",
                    "checkpoint",
                    "interrupt",
                ],
            })
        else:
            self._send_json(404, {"error": "not found"})

    def _handle_llm_check(self) -> None:
        """Make one minimal real LLM call to verify the API configured in .env."""
        if USE_MOCK:
            self._send_json(200, {
                "ok": True, "mock": True,
                "model": "mock", "message": "Mock 模式：未调用真实 API。",
            })
            return
        try:
            from concept_platform.runtime_config import API_KEY, BASE_URL, LAYER_MODEL_ID
            from concept_platform.layer_agents import HttpProviderAdapter
            from concept_platform.agents import ProviderRequest

            adapter = HttpProviderAdapter(
                api_key=API_KEY, base_url=BASE_URL,
                model_id=LAYER_MODEL_ID, model_version="connectivity-check",
            )
            request = ProviderRequest(
                provider_id="web-demo", model_id=LAYER_MODEL_ID, model_version="connectivity-check",
                agent_id="connectivity-check", agent_version="1", prompt_template_version="1",
                system_instruction='只输出一个 JSON 对象：{"status":"ok"}。不要输出其他内容。',
                task_input={"check": "connectivity"}, task_context={},
                output_schema={"type": "object", "properties": {"status": {"type": "string"}}},
                tool_allowlist=(), token_budget=512,
            )
            async def call_with_retry(attempts: int = 3):
                last = None
                for _ in range(attempts):
                    try:
                        return await adapter.complete(request)
                    except Exception as exc:
                        last = exc
                raise last  # type: ignore[misc]

            start = time.monotonic()
            response = asyncio.run(call_with_retry())
            elapsed = round(time.monotonic() - start, 2)
            self._send_json(200, {
                "ok": True, "mock": False, "model": LAYER_MODEL_ID,
                "base_url": BASE_URL, "elapsed_sec": elapsed,
                "response": response.structured_output,
                "message": "真实 LLM 连接正常。",
            })
        except Exception as exc:
            self._send_json(200, {
                "ok": False, "mock": False,
                "error": f"{type(exc).__name__}: {exc}"[:300],
                "message": "真实 LLM 连接失败，请检查 .env 中的 API 凭据与网络。",
            })

    def _handle_orchestrate(self, path: str) -> None:
        from langgraph.types import Command
        from concept_platform.concept_orchestrator import initial_state

        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")

            if path == "/api/orchestrate":
                concepts = [str(c).strip() for c in payload.get("concepts", []) if str(c).strip()]
                if not concepts[:1] or len(concepts) > 10:
                    self._send_json(400, {"error": "Provide 1-10 concepts"})
                    return
                thread_id = f"orch-{int(time.time() * 1000)}"
                graph = _build_orchestrator()
                _ORCHESTRATOR_GRAPHS[thread_id] = graph
                state = initial_state(
                    run_id=f"orch-run-{thread_id}",
                    brief_version="brief-v1",
                    context_manifest_hash="sha256:demo",
                    concepts=concepts,
                )
                start = time.monotonic()
                result = asyncio.run(graph.ainvoke(state, {"configurable": {"thread_id": thread_id}}))
                elapsed = round(time.monotonic() - start, 1)
                interrupt_value = result.get("__interrupt__", [None])[0]
                portfolio = _jsonable(result.get("concept_portfolio", {}))
                self._send_json(200, {
                    "thread_id": thread_id,
                    "mode": "mock" if USE_MOCK else "real",
                    "elapsed_sec": elapsed,
                    "portfolio": portfolio,
                    "options": interrupt_value.value["options"] if interrupt_value else [],
                    "kind": interrupt_value.value["kind"] if interrupt_value else None,
                })
                return

            thread_id = str(payload.get("thread_id") or "")
            concept_id = str(payload.get("concept_id") or "")
            graph = _ORCHESTRATOR_GRAPHS.get(thread_id)
            if graph is None:
                self._send_json(404, {"error": "Unknown thread_id"})
                return
            if not concept_id:
                self._send_json(400, {"error": "concept_id is required"})
                return
            result = asyncio.run(graph.ainvoke(
                Command(resume={"concept_id": concept_id, "action": "select"}),
                {"configurable": {"thread_id": thread_id}},
            ))
            self._send_json(200, {
                "selection": _jsonable(result.get("selection", {})),
                "portfolio": _jsonable(result.get("concept_portfolio", {})),
            })
        except Exception as exc:
            self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/api/orchestrate", "/api/orchestrate/select"):
            self._handle_orchestrate(path)
            return
        if path in (
            "/api/newflow/start",
            "/api/newflow/resume",
            "/api/newflow/report",
            "/api/newflow/license",
        ):
            _handle_newflow(self, path)
            return
        self._send_json(404, {"error": "not found"})


def main() -> None:
    port = int(os.environ.get("WEB_DEMO_PORT", "8000"))
    mode = "MOCK" if USE_MOCK else "REAL (LLM via .env)"
    server = ThreadingHTTPServer(("0.0.0.0", port), DemoHandler)
    print(f"Web demo [{mode}] ready at http://localhost:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
