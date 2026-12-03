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
    IdeaProposal,
    IdeaService,
    RetrievedEvidence,
    make_description_confirmation_node,
    make_description_node,
    make_idea_node,
    make_idea_selection_node,
)
from concept_platform.layer_agents import HttpProviderAdapter, create_layer_agent_node
from concept_platform.rule_checks import (
    ConflictCheckService,
    ConflictRuleEngine,
    make_conflict_check_node,
)
from concept_platform.runtime_config import API_KEY, BASE_URL, LAYER_MODEL_ID, _require_credentials

MODEL_VERSION = "real-flow-v1"
KNOWLEDGE_DIR = Path(__file__).resolve().parents[2] / "docs" / "agent-knowledge"

NO_FILLER_RULE = (
    "禁止使用重复单字母、连续相同字符、占位符或同义反复来凑长度；"
    "每个字段必须写成具体、互不重复的工程语句，数值必须写明适用条件与来源属性。"
)

DESCRIPTION_INSTRUCTION = (
    "你是整车概念设计文档撰写 Agent。基于用户的关键理念语句和 RAG 证据，"
    "输出一份详细、具体、可直接交给 8 个领域子 Agent 工作的整车设计 description。"
    "必须覆盖市场定位、设计主旨、架构决策、整车级目标、8 个领域的职责/接口/约束和验证计划。"
    "硬性字段要求：domain_briefs 必须恰好 8 条，domain_id 依次取 body、interior、chassis、"
    "drive、energy、ee、thermal、adas；每条 domain_brief 的 required_decisions、interfaces、"
    "constraints 都至少 1 项，禁止空数组。architecture_decisions 至少 2 条，"
    "vehicle_level_targets 至少 3 条，validation_plan 至少 1 项。"
    "source_ids 只能填写 rag_context 中真实出现的 evidence_id，否则必须为空数组，禁止编造。"
    + NO_FILLER_RULE
)

IDEA_INSTRUCTION = (
    "你是整车概念方案生成 Agent。基于冻结的 description，生成指定数量的、彼此有实质差异的 Idea。"
    "每个 Idea 都必须详细、完整，并给出全部 8 个领域的 domain_focus、架构决策、目标增量、"
    "差异化、收益、权衡、风险与验证项，使每个领域工具都能立即开展工作。"
    "硬性字段要求：每个 Idea 的 domain_focus 必须恰好 8 条，domain_id 依次取 body、interior、"
    "chassis、drive、energy、ee、thermal、adas；每条 required_decisions 和 handoff_expectations "
    "至少 1 项。architecture_decisions 至少 2 条，target_deltas 至少 2 条，differentiators 至少 2 项，"
    "benefits、tradeoffs、risks、validation_items 各至少 1 项，禁止空数组。"
    "source_ids 只能填写冻结 description 的 evidence_refs 中真实出现的 evidence_id，否则必须为空数组，禁止编造。"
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
            timeout_seconds=180.0,
            max_schema_repairs=3,
        )
    )
    providers = ProviderRegistry()
    providers.register("real-llm", LAYER_MODEL_ID, MODEL_VERSION, adapter)
    return AgentExecutor(agents, providers)


def build_real_overrides(
    *,
    artifact_store: ArtifactStore,
    context_manifest_hash: str,
    project_id: str = "real-project",
    concept_id: str = "real-concept",
    idea_budget: int = 5,
    token_budget: int = 12000,
) -> dict[str, Callable[..., Any]]:
    _require_credentials()
    adapter = HttpProviderAdapter(
        api_key=API_KEY,
        base_url=BASE_URL,
        model_id=LAYER_MODEL_ID,
        model_version=MODEL_VERSION,
        timeout_seconds=180.0,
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
        ),
        artifact_store=artifact_store,
        rag=rag,
        agent_id=DESCRIPTION_AGENT_ID,
        agent_version="description-real-v1",
    )
    idea_service = IdeaService(
        executor=_executor(
            adapter,
            agent_id=IDEA_AGENT_ID,
            version="idea-real-v1",
            input_schema=IdeaInput,
            output_schema=IdeaProposal,
            instruction=IDEA_INSTRUCTION,
            token_budget=token_budget,
        ),
        artifact_store=artifact_store,
        agent_id=IDEA_AGENT_ID,
        agent_version="idea-real-v1",
        idea_budget=idea_budget,
    )
    conflict_service = ConflictCheckService(
        engine=ConflictRuleEngine.from_file(), artifact_store=artifact_store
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
        ),
        "conflict_check": make_conflict_check_node(conflict_service),
    }
