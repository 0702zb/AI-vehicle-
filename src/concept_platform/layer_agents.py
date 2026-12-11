"""Layer agent with five design-domain tools plus the E/E cross-domain foundation.

The Layer Router is called once per initial run. Selected domain agents run in
dependency waves: tools in one wave run concurrently, each downstream wave receives
structured ``upstream_handoffs`` built from earlier claims, and the backend rejects
references to facts that were not handed over. The conflict checker may send only
the implicated domains back for a targeted revision; the router is not called again
and frozen handoffs come from the persisted ledger.
"""

from __future__ import annotations

import asyncio
import json
import ssl
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field

try:
    import truststore
except ImportError:  # pragma: no cover - optional enterprise certificate support
    truststore = None

from concept_platform.agents import (
    AgentBackendValidationError,
    AgentDefinition,
    AgentExecutionResult,
    AgentExecutor,
    AgentInput,
    AgentProposal,
    AgentRegistry,
    AgentTaskContext,
    ProviderAdapter,
    ProviderRegistry,
    ProviderRequest,
    ProviderResponse,
)
from concept_platform.assessment_schemas import LayerAssessment, LayerClaim
from concept_platform.config import Environment
from concept_platform.domain_knowledge import render_domain_detail
from concept_platform.engineering_knowledge import (
    DOMAIN_PACKS,
    DOMAIN_SUBMITTABLE_PROPERTY_IDS,
    ConfidenceLevel,
    EvidenceClass,
)
from concept_platform.key_metrics import (
    KeyMetric,
    coerce_scalar,
    metrics_by_domain,
    render_contract_line,
)
from concept_platform.prompts import (
    LAYER_SHARED_SYSTEM_PROMPT,
    SCOPE_ENVELOPE_RULE,
    render_domain_pack,
)
from concept_platform.state import NodeStatus, RunState

LAYER_AGENT_VERSION = "layer-v1"
DEFAULT_PROVIDER_ID = "layer-llm"
DEFAULT_MODEL_ID = "layer-model"
DEFAULT_MODEL_VERSION = "layer-model-v1"
ROUTER_AGENT_ID = "layer_router"

# One shared rule set for every domain tool agent.
SHARED_RULES = (
    "所有领域工具只生成本领域架构报告：描述设计、组件与本领域的工程取舍；"
    "只基于已冻结的概念文本、RAG 检索到的证据以及本轮注入的 upstream_handoffs；"
    "不得编造来源、测试结果或法规结论，概念或证据中确有数值时必须引用来源并说明适用条件；"
    "rag_context 为空时 evidence_refs 必须为空数组；"
    "数值类声明只允许整车关键指标契约中的主体，不得输出契约之外的任何数值指标；"
    "契约内每个指标都必须给出具体单点估计值（依据知识包经验带与整车定位，标 ASSUMED），"
    "不得用 UNKNOWN、待定、null 或空值回避取值；"
    "输出必须是一个简洁 JSON：summary 写唯一的架构报告，property_impacts 至少一条，"
    "且其中必须有一条 property_id=cost_mek 的成本增量：有成本依据时给出 delta_value、"
    "delta_basis（per_vehicle/one_off/annual）和 delta_unit（只写币种代码 CNY，平台按单一币种"
    "汇总且不做换算，非 CNY 金额只展示、不进合计），没有依据时 delta_value 置 null、"
    "evidence_class 设为 unknown，并在 engineering_implications 说明缺哪些成本数据；"
    "不得编造单价、成本基线或目标，也不得把未知增量写成 0；"
    "允许消费 upstream_handoffs 中显式交接的上游数值，但必须在 claims 中以 "
    "upstream:<上游原 subject> 的形式引用（例：upstream:body.wheelbase_mm）；"
    "引用时必须原值转述，不得改写数值；交接只允许一跳，不得写成 upstream:upstream:...；"
    "不得引用本轮未交接的域、不得改写或推断上游未给出的数值、不得替其它领域下结论，"
    "也不得把 upstream_handoffs 当作 evidence_refs；"
    "upstream_handoffs 中 status 为 blocked 或 FAIL 的上游，凡依赖它的结论只能写 blocked 或 unknown。"
)

REVISION_RULE = (
    "定向再生时 task_input.conflict_feedback 非空：逐条回应列出的冲突，"
    "修改相关 claim 的 value 或说明不能修改的理由；subject 必须保持不变，"
    "并参考 task_input.previous_claims 重新输出完整 JSON，不得只输出差异。"
    "task_input.missing_claims 非空表示上一版缺失或只给了占位值：本版必须为这些主体"
    "给出具体单点估计（标 ASSUMED），不得再次输出 UNKNOWN、待定或 null。"
)

# Higher value means a worse outcome. Used only to reduce tool results to one node status.
_STATUS_SEVERITY = {
    NodeStatus.SUPPORTED: 0,
    NodeStatus.ASSUMPTION: 1,
    NodeStatus.UNKNOWN: 2,
    NodeStatus.BLOCKED: 3,
    NodeStatus.FAIL: 4,
}


def build_task_context(
    state: RunState, allowed_evidence: dict[str, str] | None = None
) -> AgentTaskContext:
    """Build the task boundary from frozen state, not hardcoded demo IDs."""
    return AgentTaskContext(
        project_id=str(state["coverage"].get("project_id", "demo-project")),
        concept_id=str(state["coverage"].get("concept_id", "demo-concept")),
        concept_version=state["brief_version"],
        context_manifest_hash=state["context_manifest_hash"],
        allowed_evidence=allowed_evidence or {},
        allowed_models={},
    )


def _blocked(source: str) -> dict[str, Any]:
    return {
        "node_status": {"layer_agent": NodeStatus.BLOCKED},
        "coverage": {"errors": [{"source": source, "status": "BLOCKED"}]},
    }


@dataclass(frozen=True)
class RAGHit:
    evidence_id: str
    project_id: str
    version: str
    context_manifest_hash: str
    text: str
    domain: str = ""


class RAGProvider(Protocol):
    """Domain-scoped retrieval hook for frozen engineering evidence."""

    def retrieve(
        self, query: str, *, top_k: int = 5, domain: str | None = None
    ) -> tuple[RAGHit, ...]: ...


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tool_name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)


class LayerRouterInput(AgentInput):
    concept: str
    available_tools: list[str]
    rag_context: list[dict[str, Any]] = Field(default_factory=list)


class LayerRouterProposal(AgentProposal):
    reasoning: str
    tool_calls: list[ToolCall] = Field(default_factory=list)


class ToolAgentInput(AgentInput):
    concept: str
    focus: str = ""
    rag_context: list[dict[str, Any]] = Field(default_factory=list)
    upstream_handoffs: list[dict[str, Any]] = Field(default_factory=list)
    conflict_feedback: list[dict[str, Any]] = Field(default_factory=list)
    previous_claims: list[dict[str, Any]] = Field(default_factory=list)
    revision_round: int = 0
    required_claims: list[str] = Field(default_factory=list)
    missing_claims: list[str] = Field(default_factory=list)


ToolAgentProposal = LayerAssessment


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    agent_id: str
    description: str


TOOL_DEFINITIONS: dict[str, ToolDefinition] = {
    "body": ToolDefinition("body", "tool_body", "车身结构与空气动力学设计工具"),
    "powertrain": ToolDefinition(
        "powertrain", "tool_powertrain", "动力总成（电驱/电池/热管理）设计工具"
    ),
    "cabin": ToolDefinition("cabin", "tool_cabin", "座舱人机、空间与 HMI 设计工具"),
    "chassis": ToolDefinition("chassis", "tool_chassis", "悬架、转向、制动与动力学设计工具"),
    "adas": ToolDefinition("adas", "tool_adas", "智驾功能、传感器与冗余设计工具"),
    "ee": ToolDefinition("ee", "tool_ee", "电子电气与软件跨域底座设计工具"),
}

#: Upstream tools each domain needs before it can cite handed-over values.
#:
#: This is the five-domain chain (body envelope -> cabin / powertrain -> chassis ->
#: adas). ``ee`` is a cross-domain foundation, so it declares no upstream and no
#: domain declares it; its constraints reach the other tools through knowledge.
HANDOFF_DEPS: Mapping[str, tuple[str, ...]] = {
    "body": (),
    "ee": (),
    "cabin": ("body",),
    "powertrain": ("body", "cabin"),
    "chassis": ("body", "powertrain"),
    "adas": ("chassis", "cabin"),
}

#: Cap on handed-off claims per upstream domain so one report cannot become the
#: consumer's whole context window. Truncation is reported in the trace.
MAX_HANDOFF_CLAIMS = 24

UPSTREAM_REF_PREFIX = "upstream:"


def render_key_metric_contract(
    domain: str, table: Mapping[str, tuple[KeyMetric, ...]] | None = None
) -> str:
    """State the exact whole-vehicle key metrics one domain must declare."""

    metrics = (table if table is not None else metrics_by_domain()).get(domain, ())
    if not metrics:
        return ""
    lines = "\n".join(render_contract_line(metric) for metric in metrics)
    return (
        f"整车关键指标契约（概念阶段只声明以下 {len(metrics)} 项）：\n"
        + lines
        + "\nclaims.subject 必须逐字使用以上主体名（不得带自拟前缀或改写），"
        "每个主体给出一个单一取值（数值/布尔/等级），不得使用区间（如 2650-3050）、null、"
        "带单位的字符串或纯文字（等级类除外）；暂定值标 evidence_class=ASSUMED，但仍须给出单个取值；"
        "禁止把 value 写成 UNKNOWN/未知/待定/空值——平台会把这类占位符视为未声明并触发一次契约修复；"
        "概念阶段请综合知识包经验带与整车定位给出最可信的单点估计（标 ASSUMED），而不是回避取值；"
        "不得输出契约之外的数值声明（平台会丢弃）；不要代替 premise.* 或其它领域填写数值。"
    )


def missing_key_metrics(
    domain: str, subjects: Sequence[str], required: Sequence[str]
) -> tuple[str, ...]:
    """Required key-metric subjects a domain report failed to declare verbatim."""

    declared = {
        subject if "." in subject else f"{domain}.{subject}"
        for subject in subjects
        if subject.strip()
    }
    return tuple(name for name in required if name not in declared)


def undetermined_key_metrics(
    domain: str, claims: Sequence[Any], required: Sequence[str]
) -> tuple[str, ...]:
    """Required subjects without a concrete value (absent or UNKNOWN/待定/空值).

    The contract asks every domain to commit to one best-estimate number; a
    placeholder value is as unusable for numeric rule checks as no claim at all,
    so both trigger the contract-repair call.
    """

    declared: dict[str, Any] = {}
    for claim in claims:
        subject = str(getattr(claim, "subject", "")).strip()
        if not subject or subject.startswith(UPSTREAM_REF_PREFIX):
            continue
        canonical = subject if "." in subject else f"{domain}.{subject}"
        if canonical in required:
            declared.setdefault(canonical, claim)
    return tuple(
        name
        for name in required
        if name not in declared
        or coerce_scalar(getattr(declared[name], "value", None)) is None
    )


#: Contract repairs per domain after the first answer (bounded for time budget).
MAX_CONTRACT_REPAIRS = 2


def apply_key_metric_fallbacks(
    domain: str,
    proposal: LayerAssessment,
    required: Sequence[str],
    *,
    table: Mapping[str, tuple[KeyMetric, ...]] | None = None,
) -> tuple[LayerAssessment, tuple[str, ...]]:
    """Inject platform fallback estimates for subjects still lacking a value.

    The KPI standard guarantees every subject a fallback, so the 14 conflict
    rules always receive numeric inputs; injected claims stay traceable through
    ``evidence_class=PLATFORM_DEFAULT`` and are listed in the node trace.
    """

    gaps = undetermined_key_metrics(domain, proposal.claims, required)
    if not gaps:
        return proposal, ()
    gap_set = set(gaps)
    metrics = {
        metric.subject: metric
        for metric in (table if table is not None else metrics_by_domain()).get(domain, ())
    }

    def fallback_claim(subject: str) -> LayerClaim | None:
        metric = metrics.get(subject)
        if metric is None or metric.fallback is None:
            return None
        return LayerClaim(
            subject=subject,
            value=metric.fallback,
            unit=None if metric.unit in ("", "-") else metric.unit,
            baseline="平台经验默认值",
            evidence_class=EvidenceClass.PLATFORM_DEFAULT,
            confidence=ConfidenceLevel.LOW,
            statement=(
                f"领域 Agent 修复后仍未给出具体值，平台按 KPI 标准经验中值 "
                f"{metric.fallback} 参与数值校核；需领域/DRE 确认。"
            ),
        )

    kept: list[LayerClaim] = []
    injected: list[str] = []
    covered: set[str] = set()
    for claim in proposal.claims:
        subject = claim.subject.strip()
        if subject.startswith(UPSTREAM_REF_PREFIX):
            kept.append(claim)
            continue
        canonical = subject if "." in subject else f"{domain}.{subject}"
        if canonical in gap_set:
            replacement = fallback_claim(canonical)
            if replacement is not None:
                kept.append(replacement)
                injected.append(canonical)
                covered.add(canonical)
            else:
                kept.append(claim)
            continue
        kept.append(claim)
    for subject in gaps:
        if subject in covered:
            continue
        replacement = fallback_claim(subject)
        if replacement is not None:
            kept.append(replacement)
            injected.append(subject)
    if not injected:
        return proposal, ()
    return (
        proposal.model_copy(update={"claims": tuple(kept)}),
        tuple(dict.fromkeys(injected)),
    )


def filter_key_metric_claims(
    proposal: LayerAssessment,
    *,
    domain: str,
    required: Sequence[str],
) -> tuple[LayerAssessment, tuple[str, ...]]:
    """Keep only contracted key metrics plus upstream citations.

    The standard allows one claim table per domain; extra numeric declarations
    are dropped (and reported in the trace) instead of silently outnumbering the
    metrics the conflict rules can actually check.
    """

    required_set = set(required)
    kept: list[Any] = []
    dropped: list[str] = []
    for claim in proposal.claims:
        subject = claim.subject.strip()
        if subject.startswith(UPSTREAM_REF_PREFIX):
            kept.append(claim)
            continue
        canonical = subject if "." in subject else f"{domain}.{subject}"
        if canonical in required_set:
            kept.append(
                claim if canonical == subject else claim.model_copy(update={"subject": canonical})
            )
        else:
            dropped.append(subject)
    if not dropped and len(kept) == len(proposal.claims):
        return proposal, ()
    return proposal.model_copy(update={"claims": tuple(kept)}), tuple(dropped)


def plan_tool_waves(tool_names: Sequence[str]) -> tuple[tuple[str, ...], ...]:
    """Order requested tools so every upstream runs in an earlier wave.

    Pure function: a tool joins the earliest wave whose upstreams have already run,
    restricted to the tools this run actually calls; an upstream the router did not
    select is projected away instead of blocking its consumers forever. Unknown
    tool names stay in the first wave so they fail as ``unknown_tool`` in the trace.
    """

    requested = tuple(dict.fromkeys(tool_names))
    present = set(requested)
    done: set[str] = set()
    remaining = list(requested)
    waves: list[tuple[str, ...]] = []
    while remaining:
        ready = tuple(
            name
            for name in remaining
            if name not in TOOL_DEFINITIONS
            or all(upstream in done for upstream in HANDOFF_DEPS[name] if upstream in present)
        )
        if not ready:
            raise ValueError("Handoff dependencies form a cycle among: " + ", ".join(remaining))
        waves.append(ready)
        done.update(ready)
        remaining = [name for name in remaining if name not in done]
    return tuple(waves)


def build_handoff(domain: str, assessment: LayerAssessment) -> dict[str, Any]:
    """Reduce an upstream report to the structured facts a consumer may use.

    ``summary`` is deliberately excluded: handing over prose invites a consumer to
    quote a sentence as a measured value. Claims keep unit, baseline and evidence
    class so the citation stays checkable.
    """

    return {
        "from_domain": domain,
        "layer_id": assessment.layer_id,
        "status": assessment.status.value,
        "claims": [
            {
                "subject": claim.subject,
                "value": claim.value,
                "unit": claim.unit,
                "baseline": claim.baseline,
                "evidence_class": claim.evidence_class.value,
                "confidence": claim.confidence.value,
            }
            for claim in assessment.claims[:MAX_HANDOFF_CLAIMS]
        ],
        "claims_truncated": max(0, len(assessment.claims) - MAX_HANDOFF_CLAIMS),
        "property_impacts": [
            {
                "property_id": impact.property_id,
                "description": impact.description,
                "evidence_class": impact.evidence_class.value,
                "confidence": impact.confidence.value,
                # A typed increment survives the boundary or the consumer is asked to
                # re-invent it from prose. ``None`` is carried as None, never as 0.0:
                # "no cost basis" and "costs nothing" are different facts downstream.
                "delta_value": impact.delta_value,
                "delta_unit": impact.delta_unit,
                "delta_basis": impact.delta_basis,
                "reuse_declaration": impact.reuse_declaration,
            }
            for impact in assessment.property_impacts
        ],
    }


def build_status_handoff(domain: str, status: NodeStatus) -> dict[str, Any]:
    """A failed domain still hands over its status, never a value.

    Without this the consumer sees no entry at all and cannot tell "the upstream was
    blocked" from "the upstream was never called".
    """

    return {
        "from_domain": domain,
        "layer_id": domain,
        "status": status.value,
        "claims": [],
        "claims_truncated": 0,
        "property_impacts": [],
    }


def handed_over_claims(
    handoffs: Sequence[Mapping[str, Any]],
) -> dict[str, Mapping[str, Any]]:
    """Citation key -> the handed-over claim that key stands for.

    Only one hop is citable. A claim whose subject already carries the prefix is a
    relay: re-keying it would let ``upstream:upstream:...`` launder a value through
    an intermediate domain.
    """

    table: dict[str, Mapping[str, Any]] = {}
    for handoff in handoffs:
        for claim in handoff["claims"]:
            subject = str(claim["subject"])
            if subject.startswith(UPSTREAM_REF_PREFIX):
                continue
            table[f"{UPSTREAM_REF_PREFIX}{subject}"] = claim
    return table


def handoff_subjects(handoffs: Sequence[Mapping[str, Any]]) -> frozenset[str]:
    """Citation keys a consumer may use: ``upstream:`` plus the upstream subject."""

    return frozenset(handed_over_claims(handoffs))


def _comparable(value: Any) -> Any:
    """Numbers compare numerically so 2900 and 2900.0 are not a rewrite."""

    if isinstance(value, bool):
        return value
    try:
        return float(value)
    except (TypeError, ValueError):
        return str(value).strip().casefold() if value is not None else None


def validate_handoff_refs(
    proposal: LayerAssessment,
    *,
    domain: str,
    allowed: Mapping[str, Mapping[str, Any]],
) -> None:
    """Reject claims that borrow another domain's authority without a handoff.

    Three failures are caught: citing an ``upstream:`` subject this run never handed
    over; restating a handed-over subject with a different value; and writing
    another domain's subject directly, even when the number happens to match.
    """

    fabricated = tuple(
        claim.subject
        for claim in proposal.claims
        if claim.subject.startswith(UPSTREAM_REF_PREFIX) and claim.subject not in allowed
    )
    if fabricated:
        raise AgentBackendValidationError(
            "Handoff reference is absent from this round's upstream_handoffs: "
            + ", ".join(fabricated[:3])
        )

    rewritten = tuple(
        claim.subject
        for claim in proposal.claims
        if claim.subject in allowed
        and _comparable(claim.value) != _comparable(allowed[claim.subject]["value"])
    )
    if rewritten:
        raise AgentBackendValidationError(
            "Handoff reference restates the upstream value with a different number: "
            + ", ".join(rewritten[:3])
        )

    foreign = tuple(
        claim.subject
        for claim in proposal.claims
        if not claim.subject.startswith(UPSTREAM_REF_PREFIX)
        and claim.subject.split(".", 1)[0] in TOOL_DEFINITIONS
        and claim.subject.split(".", 1)[0] != domain
    )
    if foreign:
        raise AgentBackendValidationError(
            "Claim asserts another domain's fact without a handoff reference: "
            + ", ".join(foreign[:3])
        )


def _previous_trace(state: RunState) -> Mapping[str, Any]:
    trace = state["coverage"].get("layer_agent_trace")
    return trace if isinstance(trace, Mapping) else {}


def _previous_tool_results(state: RunState) -> dict[str, dict[str, Any]]:
    results = _previous_trace(state).get("tool_results")
    if not isinstance(results, Mapping):
        return {}
    return {
        str(domain): dict(result)
        for domain, result in results.items()
        if isinstance(result, Mapping)
    }


def _previous_assessments(state: RunState) -> dict[str, Any]:
    raw = state["coverage"].get("layer_agent_assessments")
    if isinstance(raw, Mapping):
        return {
            str(domain): dict(assessment)
            for domain, assessment in raw.items()
            if isinstance(assessment, Mapping)
        }
    return {
        domain: dict(result["assessment"])
        for domain, result in _previous_tool_results(state).items()
        if isinstance(result.get("assessment"), Mapping)
    }


def _previous_calls(state: RunState) -> dict[str, ToolCall]:
    calls = _previous_trace(state).get("tool_calls")
    parsed: dict[str, ToolCall] = {}
    if not isinstance(calls, (list, tuple)):
        return parsed
    for raw in calls:
        if not isinstance(raw, Mapping):
            continue
        try:
            call = ToolCall.model_validate(raw)
        except Exception:
            continue
        parsed[call.tool_name] = call
    return parsed


def _regeneration_targets(state: RunState) -> tuple[str, ...]:
    raw = state["coverage"].get("conflict_targets")
    if not isinstance(raw, (list, tuple)):
        return ()
    targets: list[str] = []
    for item in raw:
        domain = str(item)
        if domain in TOOL_DEFINITIONS and domain not in targets:
            targets.append(domain)
    return tuple(targets)


def _feedback_for(state: RunState, domain: str) -> list[dict[str, Any]]:
    feedback = state["coverage"].get("conflict_feedback")
    if not isinstance(feedback, Mapping):
        return []
    items = feedback.get(domain)
    if not isinstance(items, (list, tuple)):
        return []
    return [dict(item) for item in items if isinstance(item, Mapping)]


def _focus_from_feedback(items: list[dict[str, Any]]) -> str:
    subjects: list[str] = []
    for item in items:
        subject = str(item.get("subject") or item.get("rule_id") or "").strip()
        if subject and subject not in subjects:
            subjects.append(subject)
    if subjects:
        return "解决跨域冲突：" + "、".join(subjects[:5])
    return "解决冲突检查报出的跨域不一致"


def _claims_from_result(result: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(result, Mapping):
        return []
    assessment = result.get("assessment")
    if not isinstance(assessment, Mapping):
        return []
    claims = assessment.get("claims")
    if not isinstance(claims, (list, tuple)):
        return []
    return [dict(claim) for claim in claims if isinstance(claim, Mapping)]


def validate_submittable_property_ids(proposal: LayerAssessment, *, domain: str) -> None:
    """Reject property ids the platform will not accept from a domain.

    The domain instruction lists the ids a domain may declare, but nothing enforced
    the list, so a model answering ``bom_cost`` instead of ``cost_mek`` produced a
    structurally valid proposal whose cost row the approval projection dropped. The
    screen then said "no domain submitted cost this run" and no assertion failed.
    That is the failure this check exists to prevent, and it is the same shape as the
    handoff rules above: a prompt is a request, the backend is the contract.

    A rejected id costs the whole domain its result, which is deliberate. Downstream
    domains see ``status=blocked`` and degrade, whereas quietly dropping the record
    would leave the report looking complete while a fact inside it vanished.
    """

    allowed = set(DOMAIN_SUBMITTABLE_PROPERTY_IDS)
    rejected = sorted({impact.property_id for impact in proposal.property_impacts} - allowed)
    if rejected:
        raise AgentBackendValidationError(
            f"{domain} declared property ids outside the submittable set: "
            + ", ".join(rejected[:3])
            + "; allowed: "
            + ", ".join(DOMAIN_SUBMITTABLE_PROPERTY_IDS)
        )


LAYER_ROUTER_SYSTEM_INSTRUCTION = (
    "你是 Layer Router。概念只输入一次。"
    "仅根据概念文字与工具职责决定调用哪些领域工具；证据检索由各子 Agent 自行完成。"
    "可选工具：" + ", ".join(TOOL_DEFINITIONS) + "。"
    "五个设计域为 body、powertrain、cabin、chassis、adas；powertrain 合并电驱、电池与热管理；"
    "ee 是跨域底座（不占五域之一），在涉及架构、算力、网络、OTA 或冗余时调用。"
    "每个工具由其 Domain Pack 定义职责；未注册领域不得调用；低风阻外观属于 body。"
    "每个领域最多调用一次；上游与下游的先后顺序由平台按依赖链编排，不需要你排序。\n"
    "reasoning 必须给出工程选择依据：说明为何调用这些领域、哪些概念线索触发了它们，"
    "以及为何其它领域不需要本次分析，不得只复述概念。\n"
    "每个 tool_calls.arguments.focus 必须是具体的本领域架构关注点（含对象与权衡方向），"
    "不得只写领域名称，不得要求跨域比较或其它领域信息，不得编造数值参数。\n"
    + SCOPE_ENVELOPE_RULE
)


def _responses_output_text(data: dict[str, Any]) -> str:
    text = data.get("output_text")
    if isinstance(text, str) and text:
        return text
    parts: list[str] = []
    for item in data.get("output") or []:
        if item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if part.get("type") in ("output_text", "text"):
                parts.append(part.get("text", ""))
    return "".join(parts)


class HttpProviderAdapter(ProviderAdapter):
    """OpenAI-compatible adapter for structured JSON output.

    Supports both /chat/completions endpoints and the Responses API
    (``/responses``, as served by Azure AI Services).
    """

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model_id: str = DEFAULT_MODEL_ID,
        model_version: str = DEFAULT_MODEL_VERSION,
        timeout_seconds: float = 60.0,
        verify: bool | str | ssl.SSLContext | None = None,
        trust_env: bool = False,
    ) -> None:
        self.api_key = api_key.strip().strip('"').strip("'")
        url = base_url.strip().strip('"').strip("'")
        path = urlparse(url).path.rstrip("/")
        self.is_responses = path.endswith("/responses")
        if not self.is_responses and not path.endswith("/chat/completions"):
            url = url.rstrip("/") + "/chat/completions"
        self.base_url = url
        self.model_id = model_id.strip().strip('"').strip("'")
        self.model_version = model_version
        self.timeout_seconds = timeout_seconds
        self.trust_env = trust_env
        if verify is not None:
            self.verify = verify
        elif truststore is not None:
            self.verify = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        else:
            self.verify = True

    async def complete(self, request: ProviderRequest) -> ProviderResponse:
        """Call an OpenAI-compatible /chat/completions endpoint for structured JSON."""

        payload: dict[str, Any] = {
            "task_input": request.task_input,
            "task_context": request.task_context,
            "output_schema": request.output_schema,
            "tool_allowlist": list(request.tool_allowlist),
            "token_budget": request.token_budget,
        }
        if request.repair_errors:
            payload["repair_errors"] = list(request.repair_errors)
            payload["repair_candidate"] = request.repair_candidate

        system_content = (
            request.system_instruction
            + "\n只输出一个 JSON 对象，且必须符合下面的 JSON Schema：\n"
            + json.dumps(request.output_schema, ensure_ascii=False)
        )
        user_content = json.dumps(payload, ensure_ascii=False)
        if self.is_responses:
            body: dict[str, Any] = {
                "model": self.model_id,
                "instructions": system_content,
                "input": user_content,
                "max_output_tokens": request.token_budget,
                "text": {"format": {"type": "json_object"}},
            }
        else:
            body = {
                "model": self.model_id,
                "messages": [
                    {"role": "system", "content": system_content},
                    {"role": "user", "content": user_content},
                ],
                "temperature": 0,
                "max_tokens": request.token_budget,
                "response_format": {"type": "json_object"},
            }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, trust_env=self.trust_env, verify=self.verify
        ) as client:
            retryable_status = {429, 500, 502, 503, 504}

            async def post() -> httpx.Response:
                last_error: Exception | None = None
                for attempt in range(4):
                    try:
                        response = await client.post(self.base_url, headers=headers, json=body)
                    except (
                        httpx.ConnectError,
                        httpx.ConnectTimeout,
                        httpx.ReadTimeout,
                        httpx.RemoteProtocolError,
                    ) as exc:
                        last_error = exc
                    else:
                        if response.status_code not in retryable_status:
                            return response
                        last_error = RuntimeError(
                            f"LLM HTTP {response.status_code}: {response.text[:300]}"
                        )
                    if attempt < 3:
                        await asyncio.sleep(min(2**attempt, 8))
                raise last_error  # type: ignore[misc]

            response = await post()
            for optional_param in (
                "text",
                "response_format",
                "max_output_tokens",
                "temperature",
                "max_tokens",
            ):
                if response.status_code == 400 and optional_param in body:
                    body.pop(optional_param)
                    response = await post()
            if response.is_redirect:
                location = response.headers.get("location", "")
                host = httpx.URL(location).host if location else "unknown"
                raise RuntimeError(
                    f"LLM HTTP {response.status_code} redirect to {host}; "
                    "the network gateway may block this endpoint."
                )
            if response.is_error:
                raise RuntimeError(
                    f"LLM HTTP {response.status_code}: {response.text}"
                ) from None
            data = response.json()
            if self.is_responses:
                if data.get("status") == "incomplete":
                    raise RuntimeError(
                        "LLM response incomplete: "
                        f"incomplete_details={data.get('incomplete_details')}; "
                        "raise the agent token budget."
                    )
                content = _responses_output_text(data)
                if not content:
                    raise RuntimeError(
                        "LLM returned no text output "
                        f"(status={data.get('status')}, "
                        f"incomplete_details={data.get('incomplete_details')})."
                    )
            else:
                content = data["choices"][0]["message"]["content"]

        text = content.strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:].strip()
        try:
            structured = json.loads(text)
        except json.JSONDecodeError as exc:
            if self.is_responses:
                details = (
                    f"status={data.get('status')}, "
                    f"incomplete_details={data.get('incomplete_details')}, "
                    f"items={[(item.get('type'), item.get('status')) for item in data.get('output') or []]}"
                )
            else:
                details = "chat-completions response"
            raise RuntimeError(
                f"LLM returned invalid JSON ({exc.msg} at char {exc.pos}); "
                f"{details} length={len(text)} tail={text[-120:]!r}"
            ) from None
        return ProviderResponse(
            structured_output=structured,
            model_version=self.model_version,
        )


def _definition(
    *,
    agent_id: str,
    input_schema: type[BaseModel],
    output_schema: type[AgentProposal],
    system_instruction: str,
    provider_id: str,
    model_id: str,
    model_version: str,
    token_budget: int = 4096,
    timeout_seconds: float = 60.0,
) -> AgentDefinition:
    return AgentDefinition(
        agent_id=agent_id,
        version=LAYER_AGENT_VERSION,
        input_schema=input_schema,
        output_schema=output_schema,
        prompt_template_version="layer-prompt-v3",
        system_instruction=system_instruction,
        provider_id=provider_id,
        model_id=model_id,
        model_version=model_version,
        tool_allowlist=frozenset(TOOL_DEFINITIONS),
        token_budget=token_budget,
        max_schema_repairs=3,
        timeout_seconds=timeout_seconds,
    )


def domain_tool_system_instruction(name: str, contract: str = "") -> str:
    """Compose one domain tool agent's instruction.

    Kept as a named function so the generated property-id whitelist can be asserted
    directly: it is built from ``DOMAIN_SUBMITTABLE_PROPERTY_IDS``, and a test that
    only saw the assembled agent definition would have to build a whole registry.
    ``contract`` is the whole-vehicle key-metric contract rendered for this domain;
    it stays a parameter because its content is per-run, not per-domain.
    """

    return (
        LAYER_SHARED_SYSTEM_PROMPT
        + "\n"
        + render_domain_pack(DOMAIN_PACKS[name])
        + "\n"
        + render_domain_detail(name)
        + ("\n" + contract if contract else "")
        + "\n"
        + SHARED_RULES
        + "\n"
        + REVISION_RULE
        + "\nlayer_id 必须等于 Domain Pack 的 domain_id。"
        + "property_impacts.property_id 只能使用 "
        + "、".join(DOMAIN_SUBMITTABLE_PROPERTY_IDS)
        + "。清单外的 id 会被后端拒绝，本域整份报告判为 blocked、下游随之降级。"
    )


def create_layer_agent_node(
    *,
    adapter: ProviderAdapter | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    provider_id: str = DEFAULT_PROVIDER_ID,
    model_id: str = DEFAULT_MODEL_ID,
    model_version: str = DEFAULT_MODEL_VERSION,
    rag: RAGProvider | None = None,
    token_budget: int = 4096,
    timeout_seconds: float = 60.0,
    claim_contract_repair: bool = False,
) -> Callable[[RunState], dict[str, Any]]:
    """Build the layer_agent node.

    Pass ``adapter`` for local mocks, or pass ``api_key``/``base_url`` to use the
    real-LLM entry point. ``rag`` injects frozen engineering evidence into both
    the router and the domain tool agents. The returned node is provider-neutral.
    """

    if adapter is None:
        if not api_key or not base_url:
            raise ValueError("Provide adapter, or both api_key and base_url.")
        adapter = HttpProviderAdapter(
            api_key=api_key,
            base_url=base_url,
            model_id=model_id,
            model_version=model_version,
        )

    agents = AgentRegistry()
    providers = ProviderRegistry(Environment.DEV)
    providers.register(provider_id, model_id, model_version, adapter)
    executor = AgentExecutor(agents, providers)

    agents.register(
        _definition(
            agent_id=ROUTER_AGENT_ID,
            input_schema=LayerRouterInput,
            output_schema=LayerRouterProposal,
            system_instruction=LAYER_ROUTER_SYSTEM_INSTRUCTION,
            provider_id=provider_id,
            model_id=model_id,
            model_version=model_version,
            token_budget=token_budget,
            timeout_seconds=timeout_seconds,
        )
    )
    rule_contracts = metrics_by_domain()
    for name, tool in TOOL_DEFINITIONS.items():
        contract = render_key_metric_contract(name, rule_contracts)
        agents.register(
            _definition(
                agent_id=tool.agent_id,
                input_schema=ToolAgentInput,
                output_schema=ToolAgentProposal,
                system_instruction=domain_tool_system_instruction(name, contract),
                provider_id=provider_id,
                model_id=model_id,
                model_version=model_version,
                token_budget=token_budget,
                timeout_seconds=timeout_seconds,
            )
        )

    async def run_router(state: RunState, concept: str) -> AgentExecutionResult:
        return await executor.execute(
            agent_id=ROUTER_AGENT_ID,
            agent_version=LAYER_AGENT_VERSION,
            task_input={
                "concept": concept,
                "available_tools": list(TOOL_DEFINITIONS),
                "rag_context": [],
            },
            context=build_task_context(state),
        )

    async def run_tool(
        state: RunState,
        concept: str,
        call: ToolCall,
        *,
        handoffs: Mapping[str, Mapping[str, Any]],
        feedback: list[dict[str, Any]],
        previous_claims: list[dict[str, Any]],
        revision_round: int,
    ) -> tuple[
        dict[str, Any], dict[str, Any] | None, NodeStatus, dict[str, Any] | None
    ]:
        tool = TOOL_DEFINITIONS.get(call.tool_name)
        if tool is None:
            return (
                {"tool_name": call.tool_name, "arguments": call.arguments, "status": "unknown_tool"},
                None,
                NodeStatus.BLOCKED,
                None,
            )

        upstream_handoffs = [
            dict(handoffs[upstream])
            for upstream in HANDOFF_DEPS[call.tool_name]
            if upstream in handoffs
        ]
        handed_over = handed_over_claims(upstream_handoffs)

        focus = str(call.arguments.get("focus", ""))
        hits = rag.retrieve(f"{concept}\n{focus}", domain=call.tool_name) if rag else ()
        rag_context = [
            {
                "evidence_id": hit.evidence_id,
                "project_id": hit.project_id,
                "version": hit.version,
                "context_manifest_hash": hit.context_manifest_hash,
                "text": hit.text,
                "domain": hit.domain or call.tool_name,
            }
            for hit in hits
        ]
        required = tuple(
            metric.subject for metric in rule_contracts.get(call.tool_name, ())
        )
        task_context = build_task_context(
            state, allowed_evidence={hit.evidence_id: hit.version for hit in hits}
        )
        task_input: dict[str, Any] = {
            "concept": concept,
            "focus": focus,
            "rag_context": rag_context,
            "upstream_handoffs": upstream_handoffs,
            "conflict_feedback": feedback,
            "previous_claims": previous_claims,
            "revision_round": revision_round,
            "required_claims": list(required),
        }
        try:
            result = await executor.execute(
                agent_id=tool.agent_id,
                agent_version=LAYER_AGENT_VERSION,
                task_input=task_input,
                context=task_context,
            )
            if isinstance(result.proposal, ToolAgentProposal):
                validate_handoff_refs(
                    result.proposal, domain=call.tool_name, allowed=handed_over
                )
                validate_submittable_property_ids(result.proposal, domain=call.tool_name)
        except AgentBackendValidationError as exc:
            trace = {
                "status": NodeStatus.BLOCKED.value,
                "summary": "",
                "directives": [],
                "evidence_refs": [],
                "rag_context": rag_context,
                "upstream_handoffs": [
                    {"from_domain": item["from_domain"], "status": item["status"]}
                    for item in upstream_handoffs
                ],
                "error": str(exc),
                "reason": "handoff_contract_violation",
            }
            return (
                {
                    "tool_name": call.tool_name,
                    "arguments": call.arguments,
                    "status": NodeStatus.BLOCKED.value,
                },
                trace,
                NodeStatus.BLOCKED,
                build_status_handoff(call.tool_name, NodeStatus.BLOCKED),
            )

        missing: tuple[str, ...] = ()
        repair_attempts = 0
        if isinstance(result.proposal, ToolAgentProposal):
            missing = undetermined_key_metrics(
                call.tool_name, result.proposal.claims, required
            )
            while (
                missing
                and claim_contract_repair
                and repair_attempts < MAX_CONTRACT_REPAIRS
            ):
                repair_attempts += 1
                repair_input = {
                    **task_input,
                    "previous_claims": [
                        claim.model_dump(mode="json")
                        for claim in result.proposal.claims
                    ],
                    "missing_claims": list(missing),
                }
                try:
                    repaired = await executor.execute(
                        agent_id=tool.agent_id,
                        agent_version=LAYER_AGENT_VERSION,
                        task_input=repair_input,
                        context=task_context,
                    )
                    if not isinstance(repaired.proposal, ToolAgentProposal):
                        break
                    validate_handoff_refs(
                        repaired.proposal, domain=call.tool_name, allowed=handed_over
                    )
                    # Checked here too: a contract repair re-generates the whole
                    # proposal, so it can reintroduce an id the first pass did not
                    # carry. Raising lands in the except below, which keeps the
                    # pre-repair result instead of accepting the illegal one.
                    validate_submittable_property_ids(repaired.proposal, domain=call.tool_name)
                except AgentBackendValidationError:
                    break
                remaining = undetermined_key_metrics(
                    call.tool_name, repaired.proposal.claims, required
                )
                if len(remaining) >= len(missing):
                    break
                result = repaired
                missing = remaining

        proposal: LayerAssessment | None = (
            result.proposal if isinstance(result.proposal, ToolAgentProposal) else None
        )
        filtered_claims: tuple[str, ...] = ()
        fallback_claims: tuple[str, ...] = ()
        if proposal is not None:
            proposal, filtered_claims = filter_key_metric_claims(
                proposal, domain=call.tool_name, required=required
            )
            proposal, fallback_claims = apply_key_metric_fallbacks(
                call.tool_name, proposal, required, table=rule_contracts
            )
            missing = undetermined_key_metrics(
                call.tool_name, proposal.claims, required
            )

        trace: dict[str, Any] | None = None
        handoff: dict[str, Any] | None = None
        if proposal is not None:
            assessment = proposal.model_dump(mode="json", exclude_unset=True)
            handoff = build_handoff(call.tool_name, proposal)
            trace = {
                "status": result.status.value,
                "summary": proposal.summary,
                "directives": [],
                "evidence_refs": [ref.evidence_id for ref in proposal.evidence_refs],
                "rag_context": rag_context,
                "upstream_handoffs": [
                    {"from_domain": item["from_domain"], "status": item["status"]}
                    for item in upstream_handoffs
                ],
                "assessment": assessment,
                "missing_key_metrics": list(missing),
                "contract_repair_attempts": repair_attempts,
                "platform_default_claims": list(fallback_claims),
                "filtered_extra_claims": list(filtered_claims),
            }
        else:
            handoff = build_status_handoff(call.tool_name, result.status)
        return (
            {"tool_name": call.tool_name, "arguments": call.arguments, "status": result.status.value},
            trace,
            result.status,
            handoff,
        )

    async def layer_agent_node(state: RunState) -> dict[str, Any]:
        concept = state["coverage"].get("selected_concept")
        if not concept:
            return _blocked("layer_agent")

        regeneration_targets = _regeneration_targets(state)
        revision_round = int(state["coverage"].get("conflict_round") or 0)
        previous_results = _previous_tool_results(state)
        previous_assessments = _previous_assessments(state)
        previous_calls = _previous_calls(state)

        router: AgentExecutionResult | None = None
        if regeneration_targets:
            calls = tuple(
                previous_calls.get(domain)
                or ToolCall(
                    tool_name=domain,
                    arguments={
                        "focus": _focus_from_feedback(_feedback_for(state, domain))
                    },
                )
                for domain in regeneration_targets
            )
            reasoning = str(
                _previous_trace(state).get("reasoning") or "targeted regeneration"
            )
        else:
            router = await run_router(state, concept)
            if (
                router.status is NodeStatus.BLOCKED
                or not isinstance(router.proposal, LayerRouterProposal)
            ):
                return _blocked("layer_router")
            calls = tuple(router.proposal.tool_calls)
            reasoning = router.proposal.reasoning

        if not calls:
            return _blocked(
                "layer_regeneration" if regeneration_targets else "layer_router"
            )

        calls_by_name: dict[str, ToolCall] = {}
        duplicates: list[str] = []
        ordered: list[ToolCall] = []
        for call in calls:
            if call.tool_name in calls_by_name:
                if call.tool_name not in duplicates:
                    duplicates.append(call.tool_name)
                continue
            calls_by_name[call.tool_name] = call
            ordered.append(call)

        waves = plan_tool_waves([call.tool_name for call in ordered])
        ledger = dict(state["coverage"].get("layer_handoff_ledger") or {})
        frozen = {name: item for name, item in ledger.items() if name not in calls_by_name}

        tool_calls: list[dict[str, Any]] = []
        tool_results: dict[str, Any] = {}
        statuses: list[NodeStatus] = []
        handoffs: dict[str, dict[str, Any]] = {}
        wave_trace: list[list[str]] = []
        truncated: list[str] = []
        for wave in waves:
            available = {**frozen, **handoffs}
            wave_results = await asyncio.gather(
                *(
                    run_tool(
                        state,
                        concept,
                        calls_by_name[name],
                        handoffs=available,
                        feedback=(
                            _feedback_for(state, name) if regeneration_targets else []
                        ),
                        previous_claims=(
                            _claims_from_result(previous_results.get(name))
                            if regeneration_targets
                            else []
                        ),
                        revision_round=revision_round if regeneration_targets else 0,
                    )
                    for name in wave
                )
            )
            wave_trace.append(list(wave))
            for name, (call_trace, result_trace, call_status, handoff) in zip(
                wave, wave_results
            ):
                tool_calls.append(call_trace)
                statuses.append(call_status)
                if result_trace is not None:
                    tool_results[name] = result_trace
                if handoff is not None:
                    handoffs[name] = handoff
                    if handoff.get("claims_truncated"):
                        truncated.append(name)

        ledger.update(handoffs)

        new_assessments = {
            name: result["assessment"]
            for name, result in tool_results.items()
            if "assessment" in result
        }
        if regeneration_targets:
            merged_results = dict(previous_results)
            merged_assessments = dict(previous_assessments)
            for domain in regeneration_targets:
                merged_results.pop(domain, None)
                merged_assessments.pop(domain, None)
            merged_results.update(tool_results)
            merged_assessments.update(new_assessments)
        else:
            merged_results = dict(tool_results)
            merged_assessments = dict(new_assessments)

        status = (
            max(statuses, key=_STATUS_SEVERITY.__getitem__)
            if statuses
            else NodeStatus.BLOCKED
        )
        coverage: dict[str, Any] = {
            "layer_agent_trace": {
                "reasoning": reasoning,
                "tool_calls": tool_calls,
                "tool_results": merged_results,
                "regeneration_targets": list(regeneration_targets),
                "revision_round": revision_round,
                "handoff_waves": wave_trace,
                "duplicate_tool_calls": duplicates,
                "frozen_handoffs": sorted(frozen),
                "truncated_handoffs": truncated,
            },
            "layer_agent_tool_calls": tool_calls,
            "layer_agent_assessments": merged_assessments,
            "layer_handoff_ledger": ledger,
            "conflict_regeneration_requested": False,
            "conflict_targets": (),
        }
        if router is not None and isinstance(router.proposal, LayerRouterProposal):
            coverage["layer_agent_router_output"] = {
                "status": router.proposal.status.value,
                "summary": router.proposal.summary,
                "reasoning": router.proposal.reasoning,
                "tool_calls": [
                    call.model_dump(mode="json") for call in router.proposal.tool_calls
                ],
            }
        return {
            "node_status": {"layer_agent": status},
            "coverage": coverage,
        }

    return layer_agent_node
