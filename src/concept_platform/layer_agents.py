"""Layer agent with domain tool agents (Body/Chassis/Drive/Energy/EE/Thermal/Interior).

The concept is sent to the layer agent once. The layer agent is an LLM that
emits tool calls; each tool is a domain agent sharing a common rule set plus
domain-specific refinement.

Domain agents are not isolated any more: they follow the handoff contract. A tool
runs only after the tools it depends on have finished, and it receives their
structured claims through ``upstream_handoffs``. What the model may consume is
therefore decided by the platform, not by the prompt, and the backend rejects any
claim that cites an upstream value this run never handed over.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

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
)
from concept_platform.assessment_schemas import LayerAssessment
from concept_platform.config import Environment
from concept_platform.domain_knowledge import render_domain_detail
from concept_platform.domains.agent_knowledge import KNOWLEDGE_DOMAIN_MAP
from concept_platform.domains.dependencies import DOMAIN_DEPENDENCIES, DomainId
from concept_platform.engineering_knowledge import (
    DOMAIN_PACKS,
    DOMAIN_SUBMITTABLE_PROPERTY_IDS,
)
from concept_platform.prompts import (
    LAYER_SHARED_SYSTEM_PROMPT,
    SCOPE_ENVELOPE_RULE,
    render_domain_pack,
)
from concept_platform.providers import (  # re-exported for existing importers
    DEFAULT_MODEL_ID,
    DEFAULT_MODEL_VERSION,
    HttpProviderAdapter,
)
from concept_platform.state import NodeStatus, RunState

LAYER_AGENT_VERSION = "layer-v1"
DEFAULT_PROVIDER_ID = "layer-llm"
ROUTER_AGENT_ID = "layer_router"

# One shared rule set for every domain tool agent.
#
# The last rule used to forbid every cross-domain reference outright, which
# contradicted both the handoff contract and the ownership table in
# docs/agent-knowledge/00-conflict-protocol.md §4 ("adas 引用算力/带宽",
# "thermal 据此校核热负荷"). The rule now states what the ownership table always
# meant: an upstream value may be used once the platform has handed it over, it may
# not be re-derived, overwritten, or passed off as evidence.
SHARED_RULES = (
    "所有领域工具只生成本领域架构报告：描述设计、组件与本领域的工程取舍；"
    "只基于已冻结的概念文本、RAG 检索到的证据以及本轮注入的 upstream_handoffs；"
    "不得编造数值目标，概念或证据中确有价值时必须引用来源并说明适用条件；"
    "rag_context 为空时 evidence_refs 必须为空数组；"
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

RESERVED_TOOLS: tuple[str, ...] = ()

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
    #: Structured claims from the upstream domains this run already finished. Empty
    #: only for a root domain, or when an upstream was never called and has no entry
    #: in the ledger; a regeneration round reuses the frozen ledger instead of
    #: handing over nothing and forcing the consumer to invent a value.
    upstream_handoffs: list[dict[str, Any]] = Field(default_factory=list)


ToolAgentProposal = LayerAssessment


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    agent_id: str
    description: str


TOOL_DEFINITIONS: dict[str, ToolDefinition] = {
    "body": ToolDefinition("body", "tool_body", "车身结构与空气动力学设计工具"),
    "chassis": ToolDefinition("chassis", "tool_chassis", "悬架、转向、制动与动力学设计工具"),
    "energy": ToolDefinition("energy", "tool_energy", "电池、高压架构、充电与能量管理工具"),
    "interior": ToolDefinition("interior", "tool_interior", "座舱人机、空间与 HMI 设计工具"),
    "drive": ToolDefinition("drive", "tool_drive", "电驱、传动与动力性设计工具"),
    "ee": ToolDefinition("ee", "tool_ee", "电子电气架构、网络与软件设计工具"),
    "thermal": ToolDefinition("thermal", "tool_thermal", "热管理与冷却回路设计工具"),
    "adas": ToolDefinition("adas", "tool_adas", "智驾功能、传感器与冗余设计工具"),
}


def _tool_domains() -> dict[str, DomainId]:
    """Map each tool name to its five-domain identity through the knowledge table.

    The engineering knowledge packs are authored per tool name (``interior``,
    ``drive``, ``energy``) while the domain chain speaks car domains (``cockpit``,
    ``powertrain``). Reusing that table keeps one translation, not two.
    """

    mapping: dict[str, DomainId] = {}
    for name in TOOL_DEFINITIONS:
        for target in KNOWLEDGE_DOMAIN_MAP.get(name, ()):
            try:
                mapping[name] = DomainId(target)
            except ValueError:
                continue  # ``shared`` is not a car domain: cross-cutting, no chain slot
            else:
                break
    return mapping


TOOL_DOMAINS: Mapping[str, DomainId] = _tool_domains()

DOMAIN_TOOLS: Mapping[DomainId, tuple[str, ...]] = {
    domain: tuple(name for name in TOOL_DEFINITIONS if TOOL_DOMAINS.get(name) is domain)
    for domain in DomainId
}

#: Handoff dependencies in tool names, derived from the five-domain chain.
#:
#: ``ee`` and ``thermal`` are cross-cutting bases in the knowledge model, so they
#: declare no upstream and nobody declares them: their constraints reach other
#: domains as retrieved evidence (see the shared knowledge packs), not as proposals.
#: Teaching them to hand off would create a node everyone depends on and nobody can
#: start without, without adding a value the ownership table assigns them.
HANDOFF_DEPS: Mapping[str, tuple[str, ...]] = {
    name: tuple(
        upstream
        for domain in DOMAIN_DEPENDENCIES[TOOL_DOMAINS[name]]
        for upstream in DOMAIN_TOOLS.get(domain, ())
    )
    if name in TOOL_DOMAINS
    else ()
    for name in TOOL_DEFINITIONS
}


def plan_tool_waves(tool_names: Sequence[str]) -> tuple[tuple[str, ...], ...]:
    """Order the requested tools so every upstream runs before its consumer.

    Pure function: no model call, no I/O, so the branch order is reproducible and
    unit-testable. A tool joins the earliest wave whose upstreams have already run,
    restricted to the tools this run actually calls: an upstream that the router did
    not select is projected away instead of blocking its consumers forever.

    Unknown tool names are kept in the first wave so they can fail as
    ``unknown_tool`` in the trace rather than silently disappearing.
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


#: Cap on handed-off claims per upstream domain. A domain that emits hundreds of
#: claims must not silently become the consumer's whole context window. The count is
#: reported as ``claims_truncated`` so a rejected citation is explainable instead of
#: looking like fabrication.
MAX_HANDOFF_CLAIMS = 24

UPSTREAM_REF_PREFIX = "upstream:"


def build_handoff(domain: str, assessment: LayerAssessment) -> dict[str, Any]:
    """Reduce an upstream report to the structured facts a consumer may use.

    ``summary`` is deliberately excluded. Handing over prose invites a consumer to
    quote a sentence as if it were a measured value, which is the failure the
    ownership table exists to prevent; claims and impacts already carry units,
    baselines and evidence classes.

    Claims the domain itself only relayed (``upstream:...``) stay in the payload for
    audit but are not re-citable, because a relay is not a handover.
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
            }
            for impact in assessment.property_impacts
        ],
    }


def build_status_handoff(domain: str, status: NodeStatus) -> dict[str, Any]:
    """A failed domain still hands over its status, never a value.

    Without this the consumer sees no entry at all and cannot tell "the upstream was
    blocked" from "the upstream was never called", so the shared rule that forces a
    dependent conclusion to ``blocked``/``unknown`` could never fire.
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
    an intermediate domain, which the ownership table forbids.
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

    Three failures are caught. Citing an ``upstream:`` subject this run never handed
    over is fabrication. Restating a handed-over subject with a different value is a
    rewrite of the owner's fact, which the citation prefix alone cannot license.
    Writing another domain's subject directly (``body.wheelbase_mm`` inside a
    chassis report) claims an ownership the domain does not have, even when the
    number happens to match.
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


def validate_submittable_property_ids(proposal: LayerAssessment, *, domain: str) -> None:
    """Reject property ids the platform will not accept from a domain.

    The domain prompt lists the four ids it may declare, but nothing enforced the
    list, so a model answering ``bom_cost`` instead of ``cost_mek`` produced a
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
    "每个领域最多调用一次；上游与下游的先后顺序由平台按依赖链编排，不需要你排序。\n"
    "每个工具由其 Domain Pack 定义职责；未注册领域不得调用；低风阻外观属于 body。\n"
    "reasoning 必须给出工程选择依据：说明为何调用这些领域、哪些概念线索触发了它们，"
    "以及为何其它领域不需要本次分析，不得只复述概念。\n"
    "每个 tool_calls.arguments.focus 必须是具体的本领域架构关注点（含对象与权衡方向），"
    "不得只写领域名称，不得要求跨域比较或其它领域信息，不得编造数值参数。\n"
    + SCOPE_ENVELOPE_RULE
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
        token_budget=4096,
    )


def select_calls(
    calls: Sequence[ToolCall], regeneration_targets: object
) -> tuple[tuple[ToolCall, ...], tuple[str, ...]]:
    """Narrow to the conflicting domains, then drop duplicate tool calls.

    A router that calls the same domain twice would produce two reports that can
    disagree while sharing one trace key; the second copy is dropped and recorded so
    the redundancy is visible instead of silent.
    """

    narrowed = tuple(calls)
    if isinstance(regeneration_targets, (list, tuple)) and regeneration_targets:
        targets = set(regeneration_targets)
        kept = tuple(call for call in narrowed if call.tool_name in targets)
        narrowed = kept or narrowed

    unique: list[ToolCall] = []
    seen: set[str] = set()
    duplicates: list[str] = []
    for call in narrowed:
        if call.tool_name in seen:
            duplicates.append(call.tool_name)
            continue
        seen.add(call.tool_name)
        unique.append(call)
    return tuple(unique), tuple(duplicates)


def domain_tool_system_instruction(name: str) -> str:
    """Compose one domain tool agent's instruction.

    Kept as a named function so the generated property-id whitelist can be asserted
    directly: it is built from ``DOMAIN_SUBMITTABLE_PROPERTY_IDS``, and a test that
    only saw the assembled agent definition would have to build a whole registry.
    """

    return (
        LAYER_SHARED_SYSTEM_PROMPT
        + "\n"
        + render_domain_pack(DOMAIN_PACKS[name])
        + "\n"
        + render_domain_detail(name)
        + "\n"
        + SHARED_RULES
        + "\nlayer_id 必须等于 Domain Pack 的 domain_id。"
        + "property_impacts.property_id 只能使用 "
        + "、".join(DOMAIN_SUBMITTABLE_PROPERTY_IDS)
        + "。"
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
        )
    )
    for name, tool in TOOL_DEFINITIONS.items():
        agents.register(
            _definition(
                agent_id=tool.agent_id,
                input_schema=ToolAgentInput,
                output_schema=ToolAgentProposal,
                system_instruction=domain_tool_system_instruction(name),
                provider_id=provider_id,
                model_id=model_id,
                model_version=model_version,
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
        handoffs: Mapping[str, dict[str, Any]],
    ) -> tuple[dict[str, Any], dict[str, Any] | None, NodeStatus, dict[str, Any] | None]:
        tool = TOOL_DEFINITIONS.get(call.tool_name)
        if tool is None:
            return (
                {"tool_name": call.tool_name, "arguments": call.arguments, "status": "unknown_tool"},
                None,
                NodeStatus.BLOCKED,
                None,
            )

        upstream_handoffs = [
            handoffs[upstream] for upstream in HANDOFF_DEPS[call.tool_name] if upstream in handoffs
        ]
        handed_over = [str(handoff["from_domain"]) for handoff in upstream_handoffs]
        focus = str(call.arguments.get("focus", ""))
        rag_context: list[dict[str, Any]] = []

        def blocked(
            reason: str, error: str
        ) -> tuple[dict[str, Any], dict[str, Any], NodeStatus, dict[str, Any]]:
            return (
                {"tool_name": call.tool_name, "arguments": call.arguments, "status": "blocked"},
                {
                    "status": NodeStatus.BLOCKED.value,
                    "summary": "",
                    "directives": [],
                    "evidence_refs": [],
                    "rag_context": rag_context,
                    "upstream_handoffs": handed_over,
                    "error": error,
                    "reason": reason,
                },
                NodeStatus.BLOCKED,
                build_status_handoff(call.tool_name, NodeStatus.BLOCKED),
            )

        try:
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
            result = await executor.execute(
                agent_id=tool.agent_id,
                agent_version=LAYER_AGENT_VERSION,
                task_input={
                    "concept": concept,
                    "focus": focus,
                    "rag_context": rag_context,
                    "upstream_handoffs": upstream_handoffs,
                },
                context=build_task_context(
                    state, allowed_evidence={hit.evidence_id: hit.version for hit in hits}
                ),
            )
            if not isinstance(result.proposal, ToolAgentProposal):
                return blocked(result.reason or "domain agent returned no proposal", "no_proposal")
            validate_handoff_refs(
                result.proposal,
                domain=call.tool_name,
                allowed=handed_over_claims(upstream_handoffs),
            )
            validate_submittable_property_ids(result.proposal, domain=call.tool_name)
        except Exception as exc:  # noqa: BLE001 - a broken domain must not abort the run
            return blocked(str(exc), type(exc).__name__)

        trace = {
            "status": result.status.value,
            "summary": result.proposal.summary,
            "directives": [],
            "evidence_refs": [ref.evidence_id for ref in result.proposal.evidence_refs],
            "rag_context": rag_context,
            "upstream_handoffs": handed_over,
            "assessment": result.proposal.model_dump(mode="json", exclude_unset=True),
        }
        return (
            {"tool_name": call.tool_name, "arguments": call.arguments, "status": result.status.value},
            trace,
            result.status,
            build_handoff(call.tool_name, result.proposal),
        )

    async def layer_agent_node(state: RunState) -> dict[str, Any]:
        concept = state["coverage"].get("selected_concept")
        if not concept:
            return _blocked("layer_agent")

        router = await run_router(state, concept)
        if router.status is NodeStatus.BLOCKED or not isinstance(router.proposal, LayerRouterProposal):
            return _blocked("layer_router")

        calls, duplicates = select_calls(
            router.proposal.tool_calls, state["coverage"].get("conflict_targets")
        )
        waves = plan_tool_waves(tuple(call.tool_name for call in calls))
        by_name = {call.tool_name: call for call in calls}

        tool_calls: list[dict[str, Any]] = []
        tool_results: dict[str, Any] = {}
        statuses: list[NodeStatus] = []

        # A regeneration round re-runs only the conflicting domains, so the upstream
        # facts it must align with are not produced again. They come from the ledger a
        # previous round wrote: without it every legitimate reference in round 2 would
        # be rejected as fabrication, which is the opposite of §7.5 (a frozen domain
        # is realigned, never overwritten). A domain re-run in this round is excluded
        # from the frozen set so its own result always wins.
        ledger: dict[str, Any] = dict(state["coverage"].get("layer_handoff_ledger") or {})
        frozen = {name: item for name, item in ledger.items() if name not in by_name}
        handoffs: dict[str, dict[str, Any]] = {}

        for wave in waves:
            wave_calls = [by_name[name] for name in wave]
            available = {**frozen, **handoffs}
            results = await asyncio.gather(
                *(run_tool(state, concept, call, available) for call in wave_calls)
            )
            for call, (call_trace, result_trace, call_status, handoff) in zip(wave_calls, results):
                tool_calls.append(call_trace)
                statuses.append(call_status)
                if result_trace is not None:
                    tool_results[call.tool_name] = result_trace
                if handoff is not None:
                    handoffs[call.tool_name] = handoff

        ledger.update(handoffs)

        status = max(statuses, key=_STATUS_SEVERITY.__getitem__) if statuses else NodeStatus.BLOCKED
        return {
            "node_status": {"layer_agent": status},
            "coverage": {
                "layer_agent_trace": {
                    "reasoning": router.proposal.reasoning,
                    "tool_calls": tool_calls,
                    "tool_results": tool_results,
                    "handoff_waves": [list(wave) for wave in waves],
                    "duplicate_tool_calls": list(duplicates),
                    "frozen_handoffs": sorted(frozen),
                    "truncated_handoffs": sorted(
                        name for name, item in handoffs.items() if item.get("claims_truncated")
                    ),
                },
                "layer_handoff_ledger": ledger,
                "layer_agent_router_output": {
                    "status": router.proposal.status.value,
                    "summary": router.proposal.summary,
                    "reasoning": router.proposal.reasoning,
                    "tool_calls": [
                        call.model_dump(mode="json") for call in router.proposal.tool_calls
                    ],
                },
                "layer_agent_tool_calls": tool_calls,
                "layer_agent_assessments": {
                    name: result["assessment"]
                    for name, result in tool_results.items()
                    if "assessment" in result
                },
            },
        }

    return layer_agent_node
