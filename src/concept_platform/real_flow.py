"""Real-LLM wiring for description -> idea -> layer fan-out -> conflict check.

Uses the OpenAI-compatible endpoint configured in .env. Every agent output is
schema-validated and stored as a versioned artifact.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from concept_platform.agents import (
    AgentDefinition,
    AgentExecutor,
    AgentRegistry,
    NodeStatus,
    ProviderRegistry,
)
from concept_platform.artifacts import ArtifactStore
from concept_platform.concept_briefing import (
    DESCRIPTION_AGENT_ID,
    IDEA_AGENT_ID,
    ConceptDescription,
    DescriptionInput,
    DescriptionService,
    IdeaInput,
    IdeaOutcome,
    IdeaProposal,
    IdeaService,
    RetrievedEvidence,
    _digest,
    _normalize_front_stage,
    _sanitize_source_ids,
    briefing_context,
    make_description_confirmation_node,
    make_description_node,
    make_idea_node,
    make_idea_selection_node,
)
from concept_platform.demo_reality import build_demo_reality_check_node
from concept_platform.graph import make_user_review_node
from concept_platform.layer_agents import HttpProviderAdapter, create_layer_agent_node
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
from concept_platform.runtime_config import (
    API_KEY,
    BASE_URL,
    LAYER_MODEL_ID,
    _property_adapter,
    _require_credentials,
)

MODEL_VERSION = "real-flow-v1"
KNOWLEDGE_DIR = Path(__file__).resolve().parents[2] / "docs" / "agent-knowledge"

NO_FILLER_RULE = (
    "禁止使用重复单字母、连续相同字符、占位符或同义反复来凑长度；"
    "每个字段必须写成具体、互不重复的工程语句，数值必须写明适用条件与来源属性。"
)

DESCRIPTION_INSTRUCTION = (
    "你是整车概念设计文档撰写 Agent。基于用户的关键理念语句和 RAG 证据，"
    "输出一份详细、具体、可直接交给 5 个设计域加 E/E 跨域底座子 Agent 工作的整车设计 description。"
    "必须覆盖市场定位、设计主旨、架构决策、整车级目标、6 个子 Agent（body、powertrain、cabin、"
    "chassis、adas 五个设计域，加 ee 跨域底座）的职责/接口/约束和验证计划。"
    "硬性字段要求：domain_briefs 必须恰好 6 条，domain_id 依次取 body、powertrain、cabin、"
    "chassis、adas、ee；其中 ee 是跨域底座，不占五域之一。每条 domain_brief 的 required_decisions、"
    "interfaces、constraints 都至少 1 项，禁止空数组。architecture_decisions 至少 2 条，"
    "vehicle_level_targets 至少 3 条，validation_plan 至少 1 项。"
    "source_ids 只能填写 rag_context 中真实出现的 evidence_id，否则必须为空数组，禁止编造。"
    + NO_FILLER_RULE
)

IDEA_INSTRUCTION = (
    "你是整车概念方案生成 Agent。基于冻结的 description，生成指定数量的、彼此有实质差异的 Idea。"
    "每个 Idea 都必须详细、完整，并给出全部 6 个子 Agent（5 个设计域加 E/E 底座）的 domain_focus、"
    "架构决策、目标增量、差异化、收益、权衡、风险与验证项，使每个领域工具都能立即开展工作。"
    "硬性字段要求：每个 Idea 的 domain_focus 必须恰好 6 条，domain_id 依次取 body、powertrain、"
    "cabin、chassis、adas、ee；其中 ee 是跨域底座。每条 required_decisions 和 handoff_expectations "
    "至少 1 项。architecture_decisions 至少 2 条，target_deltas 至少 2 条，differentiators 至少 2 项，"
    "benefits、tradeoffs、risks、validation_items 各至少 1 项，禁止空数组。"
    "字符下限是 schema 的硬性要求（按 Unicode 字符计数，一个汉字计 1 个字符）：title 至少 4 个字符；"
    "design_principle 至少 80 个字符，必须写成完整的工程原理陈述，讲清机制、因果与取舍，不得写成标语式短语；"
    "detailed_description 至少 200 个字符，需展开整体架构、域间协同与典型使用场景；"
    "每条 domain_focus.focus 至少 40 个字符，写明本域设计对象与权衡方向。未达长度下限的整份输出会被拒收。"
    "source_ids 只能填写冻结 description 的 evidence_refs 中真实出现的 evidence_id，否则必须为空数组，禁止编造。"
    "若 task_input 包含 idea_batch，则本次必须恰好生成 batch_size 个 Idea，idea_id 必须带批号保证全局唯一，"
    "标题不得与 exclude_titles 中的任何标题相同。"
    + NO_FILLER_RULE
)


class LocalDocRAG:
    """Local keyword retrieval over docs/agent-knowledge, with no network calls."""

    def __init__(
        self,
        manifest_hash: str,
        project_id: str = "real-project",
        root: Path = KNOWLEDGE_DIR,
    ) -> None:
        self.manifest_hash = manifest_hash
        self.project_id = project_id
        self.docs: list[tuple[str, str]] = []
        for path in sorted(root.glob("*.md")):
            self.docs.append((path.stem, path.read_text(encoding="utf-8")))

    def retrieve(self, query: str, *, top_k: int = 6) -> tuple[RetrievedEvidence, ...]:
        tokens = {
            item
            for item in re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z]{3,}", query)
            if len(item) >= 2
        }
        scored: list[tuple[int, str, str]] = []
        for name, text in self.docs:
            score = sum(text.count(token) for token in tokens)
            scored.append((score, name, text))
        scored.sort(key=lambda item: item[0], reverse=True)
        hits: list[RetrievedEvidence] = []
        for score, name, text in scored[:top_k]:
            if score == 0:
                continue
            hits.append(
                RetrievedEvidence(
                    evidence_id=f"doc:{name}",
                    project_id=self.project_id,
                    version="v1",
                    context_manifest_hash=self.manifest_hash,
                    text=text[:1800],
                    domain=name,
                )
            )
        return tuple(hits)


def _executor(
    adapter: HttpProviderAdapter,
    *,
    agent_id: str,
    version: str,
    input_schema,
    output_schema,
    instruction: str,
    token_budget: int,
    timeout_seconds: float = 180.0,
) -> AgentExecutor:
    agents = AgentRegistry()
    agents.register(
        AgentDefinition(
            agent_id=agent_id,
            version=version,
            input_schema=input_schema,
            output_schema=output_schema,
            prompt_template_version="real-flow-v1",
            system_instruction=instruction,
            provider_id="real-llm",
            model_id=LAYER_MODEL_ID,
            model_version=MODEL_VERSION,
            context_scope=frozenset({"brief", "description", "idea"}),
            token_budget=token_budget,
            timeout_seconds=timeout_seconds,
            max_schema_repairs=3,
        )
    )
    providers = ProviderRegistry()
    providers.register("real-llm", LAYER_MODEL_ID, MODEL_VERSION, adapter)
    return AgentExecutor(agents, providers)


def _idea_batch_sizes(total: int) -> list[int]:
    sizes: list[int] = []
    remaining = total
    while remaining:
        if remaining <= 3:
            sizes.append(remaining)
            remaining = 0
        elif remaining == 4:
            sizes.extend((2, 2))
            remaining = 0
        else:
            sizes.append(3)
            remaining -= 3
    return sizes


class _BatchedIdeaService(IdeaService):
    """Generate one idea budget in model-sized batches, then merge and store once.

    A full 5-idea proposal exceeds what one real-LLM response can hold, so the
    model trims fields below the schema minimums. Each batch keeps the required
    per-field detail and the merged proposal is validated and stored as usual.
    """

    async def generate(self, state) -> IdeaOutcome:
        coverage = state["coverage"]
        description_ref = coverage.get("description_confirmed_ref") or coverage.get(
            "description_ref"
        )
        if not isinstance(description_ref, str) or not description_ref:
            return IdeaOutcome(
                NodeStatus.BLOCKED, None, (), "Confirmed description reference is missing."
            )
        description = await self.load_description(description_ref)
        if (
            description.get("context_manifest_hash") != state["context_manifest_hash"]
            or description.get("brief_version") != state["brief_version"]
        ):
            raise ValueError("Description artifact is outside the frozen run scope.")

        document = description["document"]
        allowed = {ref["evidence_id"]: ref["version"] for ref in document["evidence_refs"]}
        context = briefing_context(state, allowed)
        base_task: dict[str, Any] = {
            "description_ref": description_ref,
            "description_version": description["description_version"],
            "description": document,
        }
        sizes = _idea_batch_sizes(self._idea_budget)
        result = None
        ideas = []
        seen_ids: set[str] = set()
        seen_titles: list[str] = []
        evidence_refs: dict[tuple[str, str, str], Any] = {}
        model_refs: dict[tuple[str, str, str], Any] = {}
        for batch_index, size in enumerate(sizes, start=1):
            task_input = {
                **base_task,
                "idea_budget": size,
                "idea_batch": {
                    "batch_index": batch_index,
                    "batch_count": len(sizes),
                    "batch_size": size,
                    "exclude_titles": list(seen_titles),
                },
            }
            result = await self._executor.execute(
                agent_id=self._agent_id,
                agent_version=self._agent_version,
                task_input=task_input,
                context=context,
            )
            if result.status is NodeStatus.BLOCKED or result.proposal is None:
                return IdeaOutcome(NodeStatus.BLOCKED, None, (), result.reason)
            if not isinstance(result.proposal, IdeaProposal):
                raise TypeError("Idea AgentDefinition must use IdeaProposal output.")
            if result.proposal.description_ref != description_ref:
                raise ValueError("Idea output does not point at the frozen description.")
            if result.proposal.description_version != description["description_version"]:
                raise ValueError("Idea output does not match the frozen description version.")
            if len(result.proposal.ideas) > size:
                raise ValueError("Idea agent exceeded the server-owned idea budget.")
            for ref in result.proposal.evidence_refs:
                evidence_refs.setdefault(
                    (ref.evidence_id, ref.version, ref.context_manifest_hash), ref
                )
            for ref in result.proposal.model_refs:
                model_refs.setdefault((ref.model_id, ref.version, ref.context_manifest_hash), ref)
            for idea in result.proposal.ideas:
                if idea.idea_id in seen_ids:
                    suffix = 2
                    candidate = f"{idea.idea_id}-{suffix}"
                    while candidate in seen_ids:
                        suffix += 1
                        candidate = f"{idea.idea_id}-{suffix}"
                    idea = idea.model_copy(update={"idea_id": candidate})
                seen_ids.add(idea.idea_id)
                ideas.append(idea)
                seen_titles.append(idea.title)
        assert result is not None
        if len(ideas) > self._idea_budget:
            raise ValueError("Idea agent exceeded the server-owned idea budget.")

        proposal = result.proposal.model_copy(
            update={
                "ideas": tuple(ideas),
                "evidence_refs": list(evidence_refs.values()),
                "model_refs": list(model_refs.values()),
            }
        )
        proposal, dropped = _sanitize_source_ids(proposal, allowed)
        proposal = _normalize_front_stage(proposal)
        assert isinstance(proposal, IdeaProposal)
        proposal, dropped_refs = self._validate_idea_refs(proposal)

        idea_refs: list[str] = []
        for idea in proposal.ideas:
            payload: dict[str, Any] = {
                "artifact_kind": "idea",
                "run_id": state["run_id"],
                "project_id": context.project_id,
                "concept_id": context.concept_id,
                "brief_version": state["brief_version"],
                "context_manifest_hash": state["context_manifest_hash"],
                "description_ref": description_ref,
                "description_version": description["description_version"],
                "dropped_source_ids": list(dropped),
                "dropped_nested_refs": dropped_refs,
                "idea": idea.model_dump(mode="json"),
                "agent_version": result.agent_version,
                "prompt_template_version": result.prompt_template_version,
            }
            payload["idea_version"] = "idea:" + _digest(payload)
            idea_refs.append(await self._artifacts.put_json(payload))

        portfolio = {
            "artifact_kind": "idea_portfolio",
            "run_id": state["run_id"],
            "project_id": context.project_id,
            "concept_id": context.concept_id,
            "brief_version": state["brief_version"],
            "context_manifest_hash": state["context_manifest_hash"],
            "description_ref": description_ref,
            "idea_refs": tuple(idea_refs),
        }
        return IdeaOutcome(
            result.status, await self._artifacts.put_json(portfolio), tuple(idea_refs)
        )


def build_real_overrides(
    *,
    artifact_store: ArtifactStore,
    context_manifest_hash: str,
    project_id: str = "real-project",
    concept_id: str = "real-concept",
    idea_budget: int = 5,
    token_budget: int = 12000,
    idea_token_budget: int = 40000,
) -> dict[str, Callable[..., Any]]:
    _require_credentials()
    adapter = HttpProviderAdapter(
        api_key=API_KEY,
        base_url=BASE_URL,
        model_id=LAYER_MODEL_ID,
        model_version=MODEL_VERSION,
        timeout_seconds=600.0,
    )
    rag = LocalDocRAG(context_manifest_hash, project_id)
    description_service = DescriptionService(
        executor=_executor(
            adapter,
            agent_id=DESCRIPTION_AGENT_ID,
            version="description-real-v1",
            input_schema=DescriptionInput,
            output_schema=ConceptDescription,
            instruction=DESCRIPTION_INSTRUCTION,
            token_budget=token_budget,
            timeout_seconds=300.0,
        ),
        artifact_store=artifact_store,
        rag=rag,
        agent_id=DESCRIPTION_AGENT_ID,
        agent_version="description-real-v1",
    )
    idea_service = _BatchedIdeaService(
        executor=_executor(
            adapter,
            agent_id=IDEA_AGENT_ID,
            version="idea-real-v1",
            input_schema=IdeaInput,
            output_schema=IdeaProposal,
            instruction=IDEA_INSTRUCTION,
            token_budget=idea_token_budget,
            timeout_seconds=600.0,
        ),
        artifact_store=artifact_store,
        agent_id=IDEA_AGENT_ID,
        agent_version="idea-real-v1",
        idea_budget=idea_budget,
    )
    conflict_service = ConflictCheckService(
        engine=ConflictRuleEngine.from_file(), artifact_store=artifact_store
    )
    property_nodes = create_property_nodes(
        adapter=_property_adapter(), property_ids=DEFAULT_PROPERTY_IDS
    )
    return {
        "description_agent": make_description_node(description_service),
        "description_confirmation": make_description_confirmation_node(description_service),
        "idea_agent": make_idea_node(idea_service),
        "idea_selection": make_idea_selection_node(idea_service),
        "layer_agent": create_layer_agent_node(
            adapter=adapter,
            model_version=MODEL_VERSION,
            token_budget=token_budget,
            timeout_seconds=300.0,
            claim_contract_repair=True,
        ),
        "conflict_check": make_conflict_check_node(conflict_service),
        "property_agent": create_property_agents_node(property_nodes=property_nodes),
        # Synthetic fixture: mass_kg 1580 <= 1600 yields PASS. It is labeled demo
        # data so nothing here reads as certified engineering output.
        "reality_check": build_demo_reality_check_node(),
        "user_review": make_user_review_node(),
        "property_check": make_property_check_node(
            PropertyCheckService(
                artifact_store=artifact_store,
                property_nodes=property_nodes,
                property_ids=DEFAULT_PROPERTY_IDS,
            )
        ),
        "rule_check": make_rule_check_node(
            RuleCheckService(engine=ConflictRuleEngine.from_file(), artifact_store=artifact_store)
        ),
    }
