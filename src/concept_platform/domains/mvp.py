"""MVP assembly: the one place that turns the domain subgraph into a platform node.

Scope follows Agent Inputs §7 — cabin package plus drive/energy. Body exists only as
a deterministic envelope assembly step, so the dependency chain has a real root
without pretending a language model produced the package.

There is deliberately no LLM router here. With two real domains, "which domains to
run" is already known from the frozen scope; asking a model would add a
non-reproducible decision and a way to skip a domain silently. Extension domains can
reintroduce routing later, in front of this node rather than inside it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from concept_platform.agents import AgentExecutor, AgentRegistry, ProviderAdapter, ProviderRegistry
from concept_platform.artifacts import ArtifactStore
from concept_platform.config import Environment
from concept_platform.domains.dependencies import DomainId
from concept_platform.domains.graph import (
    aggregate_domain_results,
    build_domain_graph,
    domain_thread_id,
)
from concept_platform.domains.knowledge import KnowledgeProvider
from concept_platform.domains.nodes import build_domain_nodes
from concept_platform.domains.schemas import build_domain_agent_definition
from concept_platform.domains.state import DomainGraphState, initial_domain_state
from concept_platform.state import NodeStatus, RunState

#: MVP builds the envelope deterministically and runs two real LLM domains.
MVP_ACTIVE_DOMAINS: tuple[DomainId, ...] = (
    DomainId.BODY,
    DomainId.COCKPIT,
    DomainId.POWERTRAIN,
)

DEFAULT_PROVIDER_ID = "domain-llm"
DEFAULT_MODEL_ID = "layer-model"
DEFAULT_MODEL_VERSION = "layer-model-v1"


def make_static_envelope_loader(
    artifact_refs: Sequence[str],
) -> Callable[[DomainGraphState], tuple[str, ...]]:
    """Frozen package envelope as an identifier list.

    The envelope is a container definition, not an engineering estimate, so it is
    loaded rather than generated. An empty list makes the body node BLOCKED, which
    is the correct answer when nobody supplied the envelope.
    """

    frozen = tuple(artifact_refs)

    def loader(state: DomainGraphState) -> tuple[str, ...]:
        _ = state
        return frozen

    return loader


def build_mvp_executor(
    adapter: ProviderAdapter,
    *,
    provider_id: str = DEFAULT_PROVIDER_ID,
    model_id: str = DEFAULT_MODEL_ID,
    model_version: str = DEFAULT_MODEL_VERSION,
    domains: Sequence[DomainId] = MVP_ACTIVE_DOMAINS,
) -> AgentExecutor:
    """Register one agent definition per LLM-backed domain on the shared executor.

    The body domain is skipped on purpose: it is deterministic, so a registered agent
    for it would be dead weight that looks callable.
    """

    agents = AgentRegistry()
    providers = ProviderRegistry(Environment.DEV)
    providers.register(provider_id, model_id, model_version, adapter)
    for domain in domains:
        if DomainId(domain) == DomainId.BODY:
            continue
        agents.register(
            build_domain_agent_definition(
                domain,
                provider_id=provider_id,
                model_id=model_id,
                model_version=model_version,
            )
        )
    return AgentExecutor(agents, providers)


def build_mvp_domain_layer(
    *,
    executor: AgentExecutor,
    artifact_store: ArtifactStore,
    knowledge: KnowledgeProvider,
    envelope_refs: Sequence[str],
    as_of: str | None = None,
    checkpointer: Any = None,
):
    """Compile the MVP subgraph: body envelope, then cockpit, then powertrain."""

    nodes = build_domain_nodes(
        executor=executor,
        artifact_store=artifact_store,
        knowledge=knowledge,
        active_domains=MVP_ACTIVE_DOMAINS,
        envelope_loader=make_static_envelope_loader(envelope_refs),
        as_of=as_of,
    )
    return build_domain_graph(
        nodes=nodes,
        active_domains=MVP_ACTIVE_DOMAINS,
        artifact_store=artifact_store,
        checkpointer=checkpointer,
    )


def default_domain_state_from_run(
    state: RunState,
    *,
    market: str = "CN",
) -> DomainGraphState:
    """Translate platform state into the subgraph contract (§4.4).

    Deliberately strict about identity: a missing project or concept id is a bug
    upstream, not something to paper over with a demo value. ``model_versions`` stays
    empty because ``RunState`` carries result ids without versions; an empty map means
    every ``model_refs`` entry is rejected, which is the safe default until the
    Engineering Core result registry is wired in.
    """

    coverage = state.get("coverage") or {}
    project_id = str(coverage.get("project_id") or "").strip()
    concept_id = str(coverage.get("concept_id") or "").strip()
    if not project_id or not concept_id:
        raise ValueError(
            "coverage.project_id and coverage.concept_id are required before the "
            "domain layer can run."
        )

    task_query = str(
        coverage.get("task_query")
        or coverage.get("selected_concept")
        or state.get("brief_version")
        or ""
    ).strip()
    if not task_query:
        raise ValueError("No task query available for evidence retrieval.")

    return initial_domain_state(
        project_id=project_id,
        concept_id=concept_id,
        concept_version=state["brief_version"],
        context_manifest_hash=state["context_manifest_hash"],
        task_query=task_query,
        market=str(coverage.get("market") or market),
        model_versions={},
    )


def make_mvp_layer_agent_node(
    *,
    executor: AgentExecutor,
    artifact_store: ArtifactStore,
    knowledge: KnowledgeProvider,
    envelope_refs: Sequence[str],
    as_of: str | None = None,
    market: str = "CN",
    state_adapter: Callable[[RunState], DomainGraphState] | None = None,
    recursion_limit: int = 50,
) -> Callable[[RunState], Awaitable[dict[str, Any]]]:
    """Return a drop-in ``layer_agent`` node for the platform graph.

    ``graph.py`` accepts node overrides, so this replaces the node without touching
    platform topology, edges, or routing. Any failure — bad state, exhausted
    recursion, a raising checkpointer — is reported as FAIL rather than escaping into
    the platform graph.
    """

    graph = build_mvp_domain_layer(
        executor=executor,
        artifact_store=artifact_store,
        knowledge=knowledge,
        envelope_refs=envelope_refs,
        as_of=as_of,
    )
    adapt = state_adapter or (lambda state: default_domain_state_from_run(state, market=market))

    async def layer_agent_node(state: RunState) -> dict[str, Any]:
        try:
            domain_state = adapt(state)
            result = await graph.ainvoke(
                domain_state,
                {
                    "recursion_limit": recursion_limit,
                    "configurable": {
                        "thread_id": domain_thread_id(
                            domain_state["concept_version"],
                            domain_state["context_manifest_hash"],
                        )
                    },
                },
            )
        except Exception as error:  # noqa: BLE001 - the platform graph must keep moving
            return {
                "node_status": {"layer_agent": NodeStatus.FAIL},
                "coverage": {
                    "domain_layer": {
                        "status": NodeStatus.FAIL.value,
                        "error_type": type(error).__name__,
                        "error": str(error)[:500],
                    }
                },
            }

        rolled = aggregate_domain_results(result)
        return {
            "node_status": {"layer_agent": rolled.overall_status},
            "coverage": {"domain_layer": rolled.as_payload()},
        }

    return layer_agent_node
