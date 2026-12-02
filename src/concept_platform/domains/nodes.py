"""LangGraph nodes for one domain agent, plus the deterministic envelope assembly.

Every node fails closed: whatever happens inside, it writes a status and marks the
domain processed. A node that raises without recording state parks the whole
subgraph at the dispatch router forever, because ``ready_domains`` can never see it
as processed.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from concept_platform.agents import AgentExecutor, AgentTaskContext
from concept_platform.artifacts import ArtifactStore
from concept_platform.domains.dependencies import (
    DomainId,
    project_dependencies,
    upstream_failures,
)
from concept_platform.domains.knowledge import DataClass, KnowledgeProvider
from concept_platform.domains.prompts import render_evidence
from concept_platform.domains.schemas import (
    DOMAIN_HANDOFF_FIELDS,
    DomainTaskInput,
    missing_handoff_fields,
)
from concept_platform.domains.state import DomainGraphState
from concept_platform.state import NodeStatus

DOMAIN_CONTEXT_SCOPE = "domain_task"
ENGINEERING_REQUEST_TOOL = "request_engineering_run"

PROPOSAL_ARTIFACT_KIND = "domain_proposal"
RETRIEVAL_ARTIFACT_KIND = "domain_retrieval_pack"
UPSTREAM_BLOCK_ARTIFACT_KIND = "domain_blocked_by_upstream"
FAILURE_ARTIFACT_KIND = "domain_failure"
ENVELOPE_ARTIFACT_KIND = "domain_envelope_assembly"


@dataclass(frozen=True)
class DomainAgentSpec:
    """Per-domain runtime settings that are not business conclusions."""

    domain: DomainId
    agent_version: str = "1.0.0"
    allowed_classes: frozenset[DataClass] = field(
        default_factory=lambda: frozenset({DataClass.PUBLIC, DataClass.INTERNAL})
    )
    top_k: int = 6

    @property
    def agent_id(self) -> str:
        return f"domain.{DomainId(self.domain).value}"

    @property
    def handoff_fields(self) -> tuple[str, ...]:
        return DOMAIN_HANDOFF_FIELDS[DomainId(self.domain)]


DOMAIN_SPECS: Mapping[DomainId, DomainAgentSpec] = {
    domain: DomainAgentSpec(domain=domain) for domain in DomainId
}


def _identity(state: DomainGraphState) -> dict[str, str]:
    """Identities every artifact must carry so audit joins never guess."""

    return {
        "project_id": state["project_id"],
        "concept_id": state["concept_id"],
        "concept_version": state["concept_version"],
        "context_manifest_hash": state["context_manifest_hash"],
    }


def _patch(
    domain: DomainId,
    status: NodeStatus,
    artifact_ref: str | None,
    assessment: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The only shape a domain node may return.

    ``assessment`` carries the comparable facts (property impacts, status) that a
    downstream consumer reads. A failed domain returns none: absence of facts is
    reported through ``domain_status``, never by an empty fact list that would look
    like "measured nothing".
    """

    patch: dict[str, Any] = {
        "domain_status": {domain.value: status},
        "domain_output_refs": {domain.value: [artifact_ref] if artifact_ref else []},
        "coverage": {domain.value: True},
    }
    if assessment is not None:
        patch["domain_assessments"] = {domain.value: dict(assessment)}
    return patch


async def _persist_failure(
    *,
    artifact_store: ArtifactStore,
    state: DomainGraphState,
    domain: DomainId,
    error: BaseException,
) -> str | None:
    """Record why a domain failed; never let a failing store hide the status write."""

    try:
        return await artifact_store.put_json(
            {
                "artifact_kind": FAILURE_ARTIFACT_KIND,
                "domain": DomainId(domain).value,
                **_identity(state),
                "error_type": type(error).__name__,
                "error": str(error)[:500],
            }
        )
    except Exception:  # noqa: BLE001 - the status write must survive a broken store
        return None


def make_domain_node(
    *,
    spec: DomainAgentSpec,
    executor: AgentExecutor,
    artifact_store: ArtifactStore,
    knowledge: KnowledgeProvider,
    dependencies: Mapping[DomainId, Sequence[DomainId]] | None = None,
    as_of: str | None = None,
):
    """Build the LangGraph node for one domain agent.

    Order of operations is fixed: propagate upstream failure, retrieve, execute,
    deterministically re-check the handoff, then persist. A model may propose; it
    may not pass.
    """

    domain = DomainId(spec.domain)

    async def domain_node(state: DomainGraphState) -> dict[str, Any]:
        failed_upstream = upstream_failures(state, domain, dependencies)
        if failed_upstream:
            reason = ", ".join(
                f"{DomainId(item).value}={state['domain_status'][item.value]}"
                for item in failed_upstream
            )
            try:
                blocked_ref = await artifact_store.put_json(
                    {
                        "artifact_kind": UPSTREAM_BLOCK_ARTIFACT_KIND,
                        "domain": domain.value,
                        **_identity(state),
                        "upstream_failures": {
                            item.value: str(state["domain_status"][item.value])
                            for item in failed_upstream
                        },
                        "reason": reason,
                    }
                )
            except Exception:  # noqa: BLE001 - blocking must not depend on the store
                blocked_ref = None
            return _patch(domain, NodeStatus.BLOCKED, blocked_ref)

        try:
            pack = knowledge.retrieve(
                query=state["task_query"],
                domain=domain.value,
                allowed_classes=spec.allowed_classes,
                market=state["market"],
                manifest_version=state["context_manifest_hash"],
                top_k=spec.top_k,
                as_of=as_of,
            )
            task_input = DomainTaskInput(
                domain=domain,
                task_query=state["task_query"],
                market=state["market"],
                evidence_status=pack.status,
                evidence_block=render_evidence(pack),
                evidence_ids=tuple(sorted(pack.source_ids)),
                model_result_ids=tuple(sorted(state["model_versions"])),
            )
            context = AgentTaskContext(
                project_id=state["project_id"],
                concept_id=state["concept_id"],
                concept_version=state["concept_version"],
                context_manifest_hash=state["context_manifest_hash"],
                allowed_evidence=pack.allowlist(),
                allowed_models=dict(state["model_versions"]),
                context_scope=frozenset({DOMAIN_CONTEXT_SCOPE}),
                requested_tools=frozenset({ENGINEERING_REQUEST_TOOL}),
            )
            result = await executor.execute(
                agent_id=spec.agent_id,
                agent_version=spec.agent_version,
                task_input=task_input.model_dump(mode="json"),
                context=context,
            )

            status = result.status
            downgrade_reason: str | None = None
            missing: tuple[str, ...] = ()
            if result.proposal is not None and status is NodeStatus.SUPPORTED:
                missing = missing_handoff_fields(domain, result.proposal.handoff)
                if missing:
                    # Backend rule: a supported claim with an empty handoff is not
                    # evidence that the upstream data exists.
                    status = NodeStatus.UNKNOWN
                    downgrade_reason = "handoff fields missing: " + ", ".join(missing)

            artifact_ref = await artifact_store.put_json(
                {
                    "artifact_kind": PROPOSAL_ARTIFACT_KIND,
                    "domain": domain.value,
                    **_identity(state),
                    "agent_id": result.agent_id,
                    "agent_version": result.agent_version,
                    "prompt_template_version": result.prompt_template_version,
                    "provider_id": result.provider_id,
                    "model_id": result.model_id,
                    "model_version": result.model_version,
                    "reported_status": str(result.status),
                    "status": status.value,
                    "downgrade_reason": downgrade_reason,
                    "missing_handoff_fields": list(missing),
                    "reason": result.reason,
                    "retrieval": {
                        "artifact_kind": RETRIEVAL_ARTIFACT_KIND,
                        "status": pack.status.value,
                        "query": pack.query,
                        "source_ids": sorted(pack.source_ids),
                        "manifest_version": state["context_manifest_hash"],
                    },
                    "proposal": result.proposal.model_dump(mode="json")
                    if result.proposal is not None
                    else None,
                }
            )
            assessment = (
                {
                    "domain": domain.value,
                    "status": status.value,
                    "reported_status": str(result.status),
                    "summary": result.proposal.summary,
                    "artifact_ref": artifact_ref,
                    "property_impacts": [
                        impact.model_dump(mode="json")
                        for impact in result.proposal.property_impacts
                    ],
                }
                if result.proposal is not None
                else None
            )
            return _patch(domain, status, artifact_ref, assessment)

        except Exception as error:  # noqa: BLE001 - fail closed and keep the graph moving
            failure_ref = await _persist_failure(
                artifact_store=artifact_store,
                state=state,
                domain=domain,
                error=error,
            )
            return _patch(domain, NodeStatus.FAIL, failure_ref)

    return domain_node


def make_envelope_assembly_node(
    *,
    envelope_loader: Callable[[DomainGraphState], Sequence[str] | Awaitable[Sequence[str]]],
    artifact_store: ArtifactStore,
):
    """Deterministic body-envelope assembly for MVP.

    The body envelope is frozen input plus model output, so no language model runs
    here. This node exists only to make the body domain's package container explicit
    for downstream cabin and powertrain branches.
    """

    domain = DomainId.BODY

    async def envelope_node(state: DomainGraphState) -> dict[str, Any]:
        try:
            loaded = envelope_loader(state)
            refs = list(await loaded) if inspect.isawaitable(loaded) else list(loaded)
            status = NodeStatus.SUPPORTED if refs else NodeStatus.BLOCKED
            artifact_ref = await artifact_store.put_json(
                {
                    "artifact_kind": ENVELOPE_ARTIFACT_KIND,
                    "domain": domain.value,
                    **_identity(state),
                    "envelope_refs": refs,
                    "status": status.value,
                    "deterministic": True,
                }
            )
            return _patch(domain, status, artifact_ref)
        except Exception as error:  # noqa: BLE001
            failure_ref = await _persist_failure(
                artifact_store=artifact_store,
                state=state,
                domain=domain,
                error=error,
            )
            return _patch(domain, NodeStatus.FAIL, failure_ref)

    return envelope_node


def build_domain_nodes(
    *,
    executor: AgentExecutor,
    artifact_store: ArtifactStore,
    knowledge: KnowledgeProvider,
    active_domains: Sequence[DomainId],
    envelope_loader: Callable[[DomainGraphState], Sequence[str] | Awaitable[Sequence[str]]]
    | None = None,
    as_of: str | None = None,
    dependencies: Mapping[DomainId, Sequence[DomainId]] | None = None,
) -> dict[DomainId, Callable[[DomainGraphState], Awaitable[dict[str, Any]]]]:
    """Build every node for the selected domains, minus the dispatch/halt pair."""

    active = {DomainId(domain) for domain in active_domains}
    projected = project_dependencies(active, dependencies)
    nodes: dict[DomainId, Callable[[DomainGraphState], Awaitable[dict[str, Any]]]] = {}
    for domain in sorted(active, key=lambda item: item.value):
        if domain is DomainId.BODY:
            if envelope_loader is None:
                raise ValueError(
                    "The body domain is deterministic in MVP; supply envelope_loader "
                    "or exclude body from active_domains."
                )
            nodes[domain] = make_envelope_assembly_node(
                envelope_loader=envelope_loader, artifact_store=artifact_store
            )
            continue
        nodes[domain] = make_domain_node(
            spec=DOMAIN_SPECS[domain],
            executor=executor,
            artifact_store=artifact_store,
            knowledge=knowledge,
            dependencies=projected,
            as_of=as_of,
        )
    return nodes
