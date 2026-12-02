"""The five-domain subgraph: the only place LangGraph is used for agent fan-out.

Platform-level sequencing (brief freeze, candidate generation, engineering requests,
reality check, expert approval, paper issuance) stays deterministic code in the
platform graph. What the graph is genuinely good at is the part with real fan-out:
independent domains that share upstream results. The platform graph
(``concept_platform/graph.py``) and the multi-concept orchestration chain
(``concept_platform/concept_orchestrator.py``) build their own ``StateGraph``; this
one is the only fan-out inside a node.
"""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from concept_platform.domains.dependencies import (
    DomainId,
    is_complete,
    pending_domains,
    project_dependencies,
    ready_domains,
    stalled_domains,
    validate_dependency_graph,
)
from concept_platform.domains.state import DomainGraphState
from concept_platform.state import NodeStatus

DISPATCH_NODE = "dispatch"
HALT_NODE = "halt"

#: Node IDs that are routing infrastructure rather than domains.
ROUTING_NODE_IDS: tuple[str, ...] = (DISPATCH_NODE, HALT_NODE)

#: Severity order for the layer rollup. This is a domain rollup, never a platform PASS.
_SEVERITY: tuple[NodeStatus, ...] = (
    NodeStatus.FAIL,
    NodeStatus.BLOCKED,
    NodeStatus.UNKNOWN,
    NodeStatus.ASSUMPTION,
    NodeStatus.SUPPORTED,
)


def route_from_dispatch(
    state: Mapping[str, Any],
    dependencies: Mapping[DomainId, Sequence[DomainId]] | None = None,
) -> list[Send] | str:
    """Pure route: fan out every dispatchable domain, stop when done, halt on a stall.

    ``checkpointer`` replay depends on this being a pure function of state, so it
    must never read a clock, a database, or a model.
    """

    ready = ready_domains(state, dependencies)
    stalled = set(stalled_domains(state, dependencies))
    dispatchable = tuple(domain for domain in ready if domain not in stalled)
    if dispatchable:
        return [Send(domain.value, dict(state)) for domain in dispatchable]
    if is_complete(state, dependencies):
        return "done"
    return HALT_NODE


def make_dispatch_node(
    dependencies: Mapping[DomainId, Sequence[DomainId]] | None = None,
):
    """Join point that also records one dispatch attempt per ready domain.

    The attempt counter is what makes a non-terminating subgraph impossible: a node
    that returns without writing ``domain_status`` leaves its domain ready, so the
    second visit to the router sees a stall instead of re-dispatching forever.
    """

    async def dispatch_node(state: DomainGraphState) -> dict[str, Any]:
        attempts = dict(state.get("dispatch_attempts") or {})
        for domain in ready_domains(state, dependencies):
            attempts[domain.value] = attempts.get(domain.value, 0) + 1
        return {"dispatch_attempts": attempts}

    return dispatch_node


def make_halt_node(
    *,
    dependencies: Mapping[DomainId, Sequence[DomainId]] | None = None,
    artifact_store: Any = None,
):
    """Mark every unprocessed domain BLOCKED so the subgraph always terminates."""

    async def halt_node(state: DomainGraphState) -> dict[str, Any]:
        statuses: dict[str, NodeStatus] = {}
        refs: dict[str, list[str]] = {}
        coverage: dict[str, bool] = {}
        stalled = {domain.value for domain in stalled_domains(state, dependencies)}
        for domain in pending_domains(state, dependencies):
            statuses[domain.value] = NodeStatus.BLOCKED
            coverage[domain.value] = True
            refs[domain.value] = []
            if artifact_store is not None:
                reason = (
                    "dispatched without recording a status; graph halted instead of looping"
                    if domain.value in stalled
                    else "dependency never became processable; graph halted"
                )
                try:
                    ref = await artifact_store.put_json(
                        {
                            "artifact_kind": "domain_unreachable",
                            "domain": domain.value,
                            "project_id": state["project_id"],
                            "concept_id": state["concept_id"],
                            "concept_version": state["concept_version"],
                            "context_manifest_hash": state["context_manifest_hash"],
                            "dispatch_attempts": (state.get("dispatch_attempts") or {}).get(
                                domain.value, 0
                            ),
                            "reason": reason,
                        }
                    )
                except Exception:  # noqa: BLE001 - halting must not depend on the store
                    ref = None
                if ref:
                    refs[domain.value] = [ref]
        return {
            "domain_status": statuses,
            "domain_output_refs": refs,
            "coverage": coverage,
        }

    return halt_node


def build_domain_graph(
    *,
    nodes: Mapping[DomainId, Callable[[DomainGraphState], Awaitable[dict[str, Any]]]],
    dependencies: Mapping[DomainId, Sequence[DomainId]] | None = None,
    active_domains: Sequence[DomainId] | None = None,
    artifact_store: Any = None,
    checkpointer: Any = None,
):
    """Compile the subgraph for the selected domains.

    ``dependencies`` is projected onto ``active_domains`` so an upstream that is not
    built in this phase cannot block the branch forever.
    """

    active = tuple(
        DomainId(domain) for domain in (active_domains if active_domains is not None else nodes)
    )
    built = {DomainId(domain) for domain in nodes}
    if built != set(active):
        raise ValueError(
            "Node mapping does not match active_domains: "
            + ", ".join(sorted(domain.value for domain in built ^ set(active)))
        )
    projected = project_dependencies(active, dependencies or validate_dependency_graph())

    builder: StateGraph = StateGraph(DomainGraphState)
    builder.add_node(DISPATCH_NODE, make_dispatch_node(projected))
    builder.add_node(
        HALT_NODE, make_halt_node(dependencies=projected, artifact_store=artifact_store)
    )
    for domain in active:
        builder.add_node(domain.value, nodes[domain])

    builder.add_edge(START, DISPATCH_NODE)
    dispatch_paths: dict[str, Any] = {domain.value: domain.value for domain in active}
    dispatch_paths["done"] = END
    dispatch_paths[HALT_NODE] = HALT_NODE
    builder.add_conditional_edges(
        DISPATCH_NODE,
        lambda state: route_from_dispatch(state, projected),
        dispatch_paths,
    )
    for domain in active:
        builder.add_edge(domain.value, DISPATCH_NODE)
    builder.add_edge(HALT_NODE, END)
    return builder.compile(checkpointer=checkpointer)


def domain_graph_snapshot(
    graph: Any,
    active_domains: Sequence[DomainId],
) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
    """Return normalized node IDs and edges for contract tests."""

    expected = {*ROUTING_NODE_IDS, *(DomainId(domain).value for domain in active_domains)}
    snapshot = graph.get_graph()
    nodes = tuple(sorted(node_id for node_id in expected if node_id in snapshot.nodes))
    edges = tuple(
        sorted(
            (edge.source, edge.target)
            for edge in snapshot.edges
            if edge.source in expected and edge.target in expected
        )
    )
    return nodes, edges


def domain_thread_id(concept_version: str, context_manifest_hash: str) -> str:
    """Stable subgraph thread identity: a new concept or manifest is a new thread."""

    digest = hashlib.sha256(f"{concept_version}|{context_manifest_hash}".encode())
    return "domain-" + digest.hexdigest()[:32]


@dataclass(frozen=True)
class DomainLayerResult:
    """What the subgraph hands back to the Orchestrator: identifiers, not prose."""

    statuses: Mapping[str, NodeStatus]
    artifact_refs: Mapping[str, tuple[str, ...]]
    coverage: Mapping[str, bool]
    overall_status: NodeStatus
    #: Comparable facts per domain (property impacts, effective status). Defaulted so
    #: callers that only need routing keep working.
    assessments: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    @property
    def failed_domains(self) -> tuple[str, ...]:
        return tuple(
            sorted(
                name
                for name, status in self.statuses.items()
                if NodeStatus(status) in {NodeStatus.FAIL, NodeStatus.BLOCKED}
            )
        )

    def as_payload(self) -> dict[str, Any]:
        """JSON-safe form for persistence and the platform event table."""

        return {
            "domain_status": {
                name: NodeStatus(status).value for name, status in self.statuses.items()
            },
            "domain_output_refs": {name: list(refs) for name, refs in self.artifact_refs.items()},
            "assessments": {name: dict(value) for name, value in self.assessments.items()},
            "coverage": dict(self.coverage),
            "overall_status": self.overall_status.value,
        }


def aggregate_domain_results(state: Mapping[str, Any]) -> DomainLayerResult:
    """Roll the domain statuses up by severity for the Orchestrator's next step."""

    statuses = {
        name: NodeStatus(status) for name, status in (state.get("domain_status") or {}).items()
    }
    refs = {name: tuple(value) for name, value in (state.get("domain_output_refs") or {}).items()}
    assessments = {
        str(name): dict(value)
        for name, value in (state.get("domain_assessments") or {}).items()
        if isinstance(value, Mapping)
    }
    coverage = dict(state.get("coverage") or {})
    present = set(statuses.values())
    overall = next((status for status in _SEVERITY if status in present), NodeStatus.UNKNOWN)
    return DomainLayerResult(
        statuses=statuses,
        artifact_refs=refs,
        coverage=coverage,
        overall_status=overall,
        assessments=assessments,
    )
