"""Front-stage agents: detailed vehicle description and selectable design ideas.

Both stages use the shared AgentExecutor and store content-addressed artifacts.
LangGraph state keeps only references; the full design documents stay in the
artifact store so downstream domain agents can consume them verbatim.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from concept_platform.agents import (
    AgentExecutionResult,
    AgentExecutor,
    AgentInput,
    AgentProposal,
    AgentTaskContext,
    EvidenceReference,
    ModelReference,
)
from concept_platform.artifacts import ArtifactStore
from concept_platform.engineering_knowledge import EvidenceClass
from concept_platform.state import NodeStatus, RunState

DESCRIPTION_AGENT_ID = "description_agent"
IDEA_AGENT_ID = "idea_agent"
DESCRIPTION_AGENT_VERSION = "description-v1"
IDEA_AGENT_VERSION = "idea-v1"


class RetrievedEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    evidence_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    context_manifest_hash: str = Field(min_length=1)
    text: str = Field(min_length=1)
    domain: str = ""


class DescriptionRAGProvider(Protocol):
    def retrieve(self, query: str, *, top_k: int = 8) -> tuple[RetrievedEvidence, ...]: ...


class DesignDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision_id: str = Field(min_length=1)
    choice: str = Field(min_length=40)
    rationale: str = Field(min_length=60)
    tradeoff: str = Field(min_length=40)
    rejected_alternatives: tuple[str, ...] = Field(default_factory=tuple)
    evidence_class: EvidenceClass
    source_ids: tuple[str, ...] = Field(default_factory=tuple)


class VehicleTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    target_id: str = Field(min_length=1)
    metric: str = Field(min_length=1)
    target_text: str = Field(min_length=30)
    baseline: str = Field(min_length=1)
    unit: str | None = None
    evidence_class: EvidenceClass
    source_ids: tuple[str, ...] = Field(default_factory=tuple)


class DomainBrief(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    domain_id: str = Field(min_length=1)
    scope: str = Field(min_length=40)
    required_decisions: tuple[str, ...] = Field(default_factory=tuple)
    interfaces: tuple[str, ...] = Field(default_factory=tuple)
    constraints: tuple[str, ...] = Field(default_factory=tuple)
    evidence_class: EvidenceClass


class ConceptDescription(AgentProposal):
    """A complete concept-stage vehicle design document, not a short summary."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    document_title: str = Field(min_length=4)
    positioning: str = Field(min_length=80)
    design_thesis: str = Field(min_length=120)
    architecture_decisions: tuple[DesignDecision, ...] = Field(default_factory=tuple, min_length=2)
    vehicle_level_targets: tuple[VehicleTarget, ...] = Field(default_factory=tuple, min_length=3)
    domain_briefs: tuple[DomainBrief, ...] = Field(default_factory=tuple, min_length=3)
    validation_plan: tuple[str, ...] = Field(default_factory=tuple, min_length=1)


class DescriptionInput(AgentInput):
    source_text: str = Field(min_length=1)
    brief_context: tuple[str, ...] = Field(default_factory=tuple)
    rag_context: tuple[dict[str, Any], ...] = Field(default_factory=tuple)


class DomainFocus(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    domain_id: str = Field(min_length=1)
    focus: str = Field(min_length=40)
    required_decisions: tuple[str, ...] = Field(default_factory=tuple)
    handoff_expectations: tuple[str, ...] = Field(default_factory=tuple)


class Idea(BaseModel):
    """A complete, independently selectable concept direction."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    idea_id: str = Field(min_length=1)
    title: str = Field(min_length=4)
    design_principle: str = Field(min_length=80)
    detailed_description: str = Field(min_length=200)
    architecture_decisions: tuple[DesignDecision, ...] = Field(default_factory=tuple, min_length=2)
    domain_focus: tuple[DomainFocus, ...] = Field(default_factory=tuple, min_length=3)
    target_deltas: tuple[VehicleTarget, ...] = Field(default_factory=tuple, min_length=2)
    differentiators: tuple[str, ...] = Field(default_factory=tuple)
    benefits: tuple[str, ...] = Field(default_factory=tuple)
    tradeoffs: tuple[str, ...] = Field(default_factory=tuple)
    risks: tuple[str, ...] = Field(default_factory=tuple)
    validation_items: tuple[str, ...] = Field(default_factory=tuple)
    evidence_refs: tuple[EvidenceReference, ...] = Field(default_factory=tuple)
    model_refs: tuple[ModelReference, ...] = Field(default_factory=tuple)


class IdeaProposal(AgentProposal):
    model_config = ConfigDict(extra="forbid", frozen=True)

    description_ref: str = Field(min_length=1)
    description_version: str = Field(min_length=1)
    ideas: tuple[Idea, ...] = Field(default_factory=tuple, min_length=2)


class IdeaInput(AgentInput):
    description_ref: str = Field(min_length=1)
    description_version: str = Field(min_length=1)
    description: dict[str, Any]
    idea_budget: int = Field(default=4, ge=2, le=8)
    idea_batch: dict[str, Any] | None = None


def briefing_context(
    state: RunState, allowed_evidence: Mapping[str, str] | None = None
) -> AgentTaskContext:
    coverage = state["coverage"]
    return AgentTaskContext(
        project_id=str(coverage.get("project_id", "demo-project")),
        concept_id=str(coverage.get("concept_id", "demo-concept")),
        concept_version=state["brief_version"],
        context_manifest_hash=state["context_manifest_hash"],
        allowed_evidence=dict(allowed_evidence or {}),
        allowed_models={},
        context_scope=frozenset({"brief", "description", "idea"}),
    )


def _digest(payload: Mapping[str, Any]) -> str:
    data = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _source_ids(proposal: ConceptDescription | IdeaProposal) -> set[str]:
    result: set[str] = set()
    if isinstance(proposal, ConceptDescription):
        for item in (*proposal.architecture_decisions, *proposal.vehicle_level_targets):
            result.update(item.source_ids)
        return result
    for idea in proposal.ideas:
        for item in (*idea.architecture_decisions, *idea.target_deltas):
            result.update(item.source_ids)
    return result


def _sanitize_source_ids(
    proposal: ConceptDescription | IdeaProposal, allowed_evidence: Mapping[str, str]
) -> tuple[ConceptDescription | IdeaProposal, tuple[str, ...]]:
    """Drop fabricated citations; keep the assumption text itself usable."""

    allowed = set(allowed_evidence)
    dropped = tuple(sorted(_source_ids(proposal) - allowed))
    if not dropped:
        return proposal, ()

    def clean(item):
        kept = tuple(value for value in item.source_ids if value in allowed)
        return item.model_copy(update={"source_ids": kept})

    if isinstance(proposal, ConceptDescription):
        cleaned = proposal.model_copy(
            update={
                "architecture_decisions": tuple(clean(item) for item in proposal.architecture_decisions),
                "vehicle_level_targets": tuple(clean(item) for item in proposal.vehicle_level_targets),
            }
        )
        return cleaned, dropped

    ideas = []
    for idea in proposal.ideas:
        ideas.append(
            idea.model_copy(
                update={
                    "architecture_decisions": tuple(clean(item) for item in idea.architecture_decisions),
                    "target_deltas": tuple(clean(item) for item in idea.target_deltas),
                }
            )
        )
    return proposal.model_copy(update={"ideas": tuple(ideas)}), dropped


def _fill(value: tuple[str, ...], default: str) -> tuple[str, ...]:
    return value or (default,)


def _normalize_front_stage(
    proposal: ConceptDescription | IdeaProposal,
) -> ConceptDescription | IdeaProposal:
    """Fill optional lists so weak LLM output remains usable and auditable."""

    if isinstance(proposal, ConceptDescription):
        decisions = tuple(
            item.model_copy(
                update={"rejected_alternatives": _fill(item.rejected_alternatives, "无备选方案说明。")}
            )
            for item in proposal.architecture_decisions
        )
        briefs = tuple(
            item.model_copy(
                update={
                    "required_decisions": _fill(item.required_decisions, "由本域报告给出关键决策。"),
                    "interfaces": _fill(item.interfaces, "声明与其他领域的接口需求。"),
                    "constraints": _fill(item.constraints, "不输出未经验证的工程结果。"),
                }
            )
            for item in proposal.domain_briefs
        )
        return proposal.model_copy(
            update={"architecture_decisions": decisions, "domain_briefs": briefs}
        )

    ideas = []
    for idea in proposal.ideas:
        decisions = tuple(
            item.model_copy(
                update={"rejected_alternatives": _fill(item.rejected_alternatives, "无备选方案说明。")}
            )
            for item in idea.architecture_decisions
        )
        focus = tuple(
            item.model_copy(
                update={
                    "required_decisions": _fill(item.required_decisions, "由本域报告给出关键决策。"),
                    "handoff_expectations": _fill(
                        item.handoff_expectations, "提供一个方向性的属性影响。"
                    ),
                }
            )
            for item in idea.domain_focus
        )
        ideas.append(
            idea.model_copy(
                update={
                    "architecture_decisions": decisions,
                    "domain_focus": focus,
                    "differentiators": _fill(idea.differentiators, "待领域工具验证。"),
                    "benefits": _fill(idea.benefits, "待领域工具验证。"),
                    "tradeoffs": _fill(idea.tradeoffs, "待领域工具验证。"),
                    "risks": _fill(idea.risks, "待领域工具验证。"),
                    "validation_items": _fill(idea.validation_items, "运行注册工程验证工具。"),
                }
            )
        )
    return proposal.model_copy(update={"ideas": tuple(ideas)})


@dataclass(frozen=True)
class DescriptionOutcome:
    status: NodeStatus
    artifact_ref: str | None
    description_version: str | None
    reason: str | None = None


class DescriptionService:
    def __init__(
        self,
        *,
        executor: AgentExecutor,
        artifact_store: ArtifactStore,
        rag: DescriptionRAGProvider | None,
        agent_id: str = DESCRIPTION_AGENT_ID,
        agent_version: str = DESCRIPTION_AGENT_VERSION,
    ) -> None:
        self._executor = executor
        self._artifacts = artifact_store
        self._rag = rag
        self._agent_id = agent_id
        self._agent_version = agent_version

    async def generate(
        self, state: RunState, source_text: str, brief_context: Sequence[str] = ()
    ) -> DescriptionOutcome:
        if not source_text.strip():
            return DescriptionOutcome(NodeStatus.BLOCKED, None, None, "User input is empty.")

        hits = self._rag.retrieve(source_text) if self._rag else ()
        for hit in hits:
            if (
                hit.project_id != briefing_context(state).project_id
                or hit.context_manifest_hash != state["context_manifest_hash"]
            ):
                raise ValueError("Retrieved evidence is outside the frozen run scope.")
        allowed = {hit.evidence_id: hit.version for hit in hits}
        context = briefing_context(state, allowed)
        task_input: dict[str, Any] = {
            "source_text": source_text,
            "brief_context": tuple(brief_context),
            "rag_context": [hit.model_dump(mode="json") for hit in hits],
        }
        result: AgentExecutionResult = await self._executor.execute(
            agent_id=self._agent_id,
            agent_version=self._agent_version,
            task_input=task_input,
            context=context,
        )
        if result.status is NodeStatus.BLOCKED or result.proposal is None:
            return DescriptionOutcome(NodeStatus.BLOCKED, None, None, result.reason)
        if not isinstance(result.proposal, ConceptDescription):
            raise TypeError("Description AgentDefinition must use ConceptDescription output.")

        proposal, dropped = _sanitize_source_ids(result.proposal, allowed)
        proposal = _normalize_front_stage(proposal)
        assert isinstance(proposal, ConceptDescription)
        payload: dict[str, Any] = {
            "artifact_kind": "concept_description",
            "run_id": state["run_id"],
            "project_id": context.project_id,
            "concept_id": context.concept_id,
            "brief_version": state["brief_version"],
            "context_manifest_hash": state["context_manifest_hash"],
            "source_text": source_text,
            "dropped_source_ids": list(dropped),
            "document": proposal.model_dump(mode="json"),
            "agent_version": result.agent_version,
            "prompt_template_version": result.prompt_template_version,
            "provider_id": result.provider_id,
            "model_id": result.model_id,
            "model_version": result.model_version,
        }
        payload["description_version"] = "description:" + _digest(payload)
        artifact_ref = await self._artifacts.put_json(payload)
        return DescriptionOutcome(
            result.status, artifact_ref, payload["description_version"]
        )

    async def load_description(self, artifact_ref: str) -> dict[str, Any]:
        payload = await self._artifacts.get_json(artifact_ref)
        if payload.get("artifact_kind") != "concept_description":
            raise ValueError("Description reference does not point at a concept description.")
        return payload


@dataclass(frozen=True)
class IdeaOutcome:
    status: NodeStatus
    portfolio_ref: str | None
    idea_refs: tuple[str, ...]
    reason: str | None = None


class IdeaService:
    def __init__(
        self,
        *,
        executor: AgentExecutor,
        artifact_store: ArtifactStore,
        agent_id: str = IDEA_AGENT_ID,
        agent_version: str = IDEA_AGENT_VERSION,
        idea_budget: int = 4,
    ) -> None:
        if not 2 <= idea_budget <= 8:
            raise ValueError("Idea budget must be between 2 and 8.")
        self._executor = executor
        self._artifacts = artifact_store
        self._agent_id = agent_id
        self._agent_version = agent_version
        self._idea_budget = idea_budget

    async def generate(self, state: RunState) -> IdeaOutcome:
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
        task_input: dict[str, Any] = {
            "description_ref": description_ref,
            "description_version": description["description_version"],
            "description": document,
            "idea_budget": self._idea_budget,
        }
        result: AgentExecutionResult = await self._executor.execute(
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
        if len(result.proposal.ideas) > self._idea_budget:
            raise ValueError("Idea agent exceeded the server-owned idea budget.")
        proposal, dropped = _sanitize_source_ids(result.proposal, allowed)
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
        return IdeaOutcome(result.status, await self._artifacts.put_json(portfolio), tuple(idea_refs))

    async def load_description(self, artifact_ref: str) -> dict[str, Any]:
        payload = await self._artifacts.get_json(artifact_ref)
        if payload.get("artifact_kind") != "concept_description":
            raise ValueError("Description reference does not point at a concept description.")
        return payload

    async def load_portfolio(self, artifact_ref: str) -> dict[str, Any]:
        payload = await self._artifacts.get_json(artifact_ref)
        if payload.get("artifact_kind") != "idea_portfolio":
            raise ValueError("Portfolio reference does not point at an idea portfolio.")
        return payload

    async def load_idea(self, artifact_ref: str) -> dict[str, Any]:
        payload = await self._artifacts.get_json(artifact_ref)
        if payload.get("artifact_kind") != "idea":
            raise ValueError("Idea reference does not point at a stored idea.")
        return payload

    @staticmethod
    def _validate_idea_refs(proposal: IdeaProposal) -> tuple[IdeaProposal, int]:
        top_level = {
            (ref.evidence_id, ref.version, ref.context_manifest_hash)
            for ref in proposal.evidence_refs
        }
        top_models = {
            (ref.model_id, ref.version, ref.context_manifest_hash) for ref in proposal.model_refs
        }
        seen: set[str] = set()
        cleaned: list[Idea] = []
        dropped = 0
        for idea in proposal.ideas:
            if idea.idea_id in seen:
                raise ValueError("Idea agent returned duplicate idea IDs.")
            seen.add(idea.idea_id)
            evidence = tuple(
                ref
                for ref in idea.evidence_refs
                if (ref.evidence_id, ref.version, ref.context_manifest_hash) in top_level
            )
            models = tuple(
                ref
                for ref in idea.model_refs
                if (ref.model_id, ref.version, ref.context_manifest_hash) in top_models
            )
            dropped += len(idea.evidence_refs) - len(evidence) + len(idea.model_refs) - len(models)
            cleaned.append(
                idea.model_copy(update={"evidence_refs": evidence, "model_refs": models})
            )
        return proposal.model_copy(update={"ideas": tuple(cleaned)}), dropped


def make_description_node(service: DescriptionService):
    async def description_node(state: RunState) -> dict[str, Any]:
        coverage = state["coverage"]
        source = coverage.get("user_input") or coverage.get("source_text") or ""
        context = coverage.get("brief_context") or ()
        outcome = await service.generate(state, str(source), tuple(context))
        patch: dict[str, Any] = {"node_status": {"description_agent": outcome.status}}
        if outcome.artifact_ref:
            patch["result_ids"] = [outcome.artifact_ref]
            patch["coverage"] = {
                "description_ref": outcome.artifact_ref,
                "description_version": outcome.description_version,
            }
        if outcome.reason:
            patch["coverage"] = {**patch.get("coverage", {}), "description_error": outcome.reason}
        return patch

    return description_node


def make_description_confirmation_node(service: DescriptionService):
    from langgraph.types import interrupt

    async def description_confirmation_node(state: RunState) -> dict[str, Any]:
        ref = state["coverage"].get("description_ref")
        if not isinstance(ref, str) or not ref:
            return {"node_status": {"description_confirmation": NodeStatus.BLOCKED}}
        payload = await service.load_description(ref)
        response = interrupt(
            {
                "kind": "description_confirmation",
                "description_ref": ref,
                "description_version": payload["description_version"],
                "title": payload["document"]["document_title"],
                "positioning": payload["document"]["positioning"],
                "instruction": "Confirm this detailed description before ideas are generated.",
            }
        )
        if not isinstance(response, Mapping) or response.get("action") != "confirm":
            return {
                "node_status": {"description_confirmation": NodeStatus.BLOCKED},
                "coverage": {"description_confirmation_error": "Description was not confirmed."},
            }
        return {
            "node_status": {"description_confirmation": NodeStatus.SUPPORTED},
            "coverage": {"description_confirmed_ref": ref},
        }

    return description_confirmation_node


def make_idea_node(service: IdeaService):
    async def idea_node(state: RunState) -> dict[str, Any]:
        if state["node_status"].get("description_confirmation") is NodeStatus.BLOCKED:
            return {"node_status": {"idea_agent": NodeStatus.BLOCKED}}
        outcome = await service.generate(state)
        patch: dict[str, Any] = {"node_status": {"idea_agent": outcome.status}}
        if outcome.portfolio_ref:
            patch["result_ids"] = [outcome.portfolio_ref]
            patch["coverage"] = {
                "idea_portfolio_ref": outcome.portfolio_ref,
                "idea_refs": outcome.idea_refs,
            }
        if outcome.reason:
            patch["coverage"] = {**patch.get("coverage", {}), "idea_error": outcome.reason}
        return patch

    return idea_node


def _idea_brief(idea: Mapping[str, Any]) -> str:
    record = idea["idea"]
    decisions = "\n".join(
        f"- {item['decision_id']}: {item['choice']} | {item['rationale']} | {item['tradeoff']}"
        for item in record["architecture_decisions"]
    )
    domains = "\n".join(
        f"- {item['domain_id']}: {item['focus']} | handoff: {'; '.join(item['handoff_expectations'])}"
        for item in record["domain_focus"]
    )
    targets = "\n".join(
        f"- {item['metric']}: {item['target_text']} ({item['baseline']})"
        for item in record["target_deltas"]
    )
    return "\n".join(
        (
            f"Title: {record['title']}",
            f"Design principle: {record['design_principle']}",
            f"Detailed description: {record['detailed_description']}",
            "Architecture decisions:\n" + decisions,
            "Domain focus:\n" + domains,
            "Vehicle-level targets:\n" + targets,
            "Differentiators: " + "; ".join(record["differentiators"]),
            "Tradeoffs: " + "; ".join(record["tradeoffs"]),
            "Validation items: " + "; ".join(record["validation_items"]),
        )
    )


def make_idea_selection_node(service: IdeaService):
    from langgraph.types import interrupt

    async def idea_selection_node(state: RunState) -> dict[str, Any]:
        portfolio_ref = state["coverage"].get("idea_portfolio_ref")
        if not isinstance(portfolio_ref, str) or not portfolio_ref:
            return {"node_status": {"idea_selection": NodeStatus.BLOCKED}}
        portfolio = await service.load_portfolio(portfolio_ref)
        summaries = []
        for ref in portfolio["idea_refs"]:
            payload = await service.load_idea(ref)
            summaries.append(
                {
                    "idea_ref": ref,
                    "idea_id": payload["idea"]["idea_id"],
                    "title": payload["idea"]["title"],
                }
            )
        response = interrupt(
            {
                "kind": "idea_selection",
                "portfolio_ref": portfolio_ref,
                "ideas": summaries,
                "instruction": "Select one idea by idea_ref or idea_id.",
            }
        )
        if not isinstance(response, Mapping):
            return {"node_status": {"idea_selection": NodeStatus.BLOCKED}}
        chosen_ref = response.get("idea_ref")
        chosen_id = response.get("idea_id")
        selected = next(
            (
                item
                for item in summaries
                if item["idea_ref"] == chosen_ref or item["idea_id"] == chosen_id
            ),
            None,
        )
        if selected is None:
            return {
                "node_status": {"idea_selection": NodeStatus.BLOCKED},
                "coverage": {"idea_selection_error": "Selected idea is not in the portfolio."},
            }
        payload = await service.load_idea(selected["idea_ref"])
        brief = _idea_brief(payload)
        return {
            "node_status": {"idea_selection": NodeStatus.SUPPORTED},
            "coverage": {
                "selected_idea_ref": selected["idea_ref"],
                "selected_idea_version": payload["idea_version"],
                "selected_idea": payload["idea"],
                "selected_concept": brief,
            },
        }

    return idea_selection_node
