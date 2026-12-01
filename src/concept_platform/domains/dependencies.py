"""Industry five-domain dependency chain used to route Layer Agent branches.

The chain encodes physical causality rather than org-chart convenience: the body
envelope is the container every other domain lives in, powertrain torque and mass
size the chassis, and chassis by-wire interfaces are the precondition for ADAS.

Everything in this module is a pure function of state. No model call, database
access, or network request belongs here: LangGraph conditional edges must stay
deterministic so a replay produces the same branch selection.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from enum import StrEnum

from concept_platform.state import NodeStatus


class DomainId(StrEnum):
    """The five domains, kept as transport-safe strings for graph node IDs."""

    BODY = "body"
    COCKPIT = "cockpit"
    POWERTRAIN = "powertrain"
    CHASSIS = "chassis"
    ADAS = "adas"


DOMAIN_LABELS: Mapping[DomainId, str] = {
    DomainId.BODY: "车身域",
    DomainId.COCKPIT: "座舱域",
    DomainId.POWERTRAIN: "动力域",
    DomainId.CHASSIS: "底盘域",
    DomainId.ADAS: "自动驾驶域",
}

#: ``upstream -> downstream`` edges of the five-domain chain.
DOMAIN_DEPENDENCIES: Mapping[DomainId, tuple[DomainId, ...]] = {
    DomainId.BODY: (),
    DomainId.COCKPIT: (DomainId.BODY,),
    DomainId.POWERTRAIN: (DomainId.BODY, DomainId.COCKPIT),
    DomainId.CHASSIS: (DomainId.BODY, DomainId.POWERTRAIN),
    DomainId.ADAS: (DomainId.CHASSIS, DomainId.COCKPIT),
}

#: MVP scope per Agent Inputs §7: cabin package plus drive/energy.
MVP_DOMAINS: frozenset[DomainId] = frozenset({DomainId.COCKPIT, DomainId.POWERTRAIN})

#: Domains that only arrive with the specialist-domain extension phase (§3.5/§7).
EXTENSION_DOMAINS: frozenset[DomainId] = frozenset({DomainId.CHASSIS, DomainId.ADAS})

#: Statuses that must propagate downstream instead of being recomputed.
FAILURE_STATUSES: frozenset[NodeStatus] = frozenset({NodeStatus.BLOCKED, NodeStatus.FAIL})


def validate_dependency_graph(
    dependencies: Mapping[DomainId, Iterable[DomainId]] | None = None,
) -> dict[DomainId, tuple[DomainId, ...]]:
    """Return a normalized copy and reject unknown upstreams or cycles."""

    graph = {
        DomainId(domain): tuple(DomainId(upstream) for upstream in upstreams)
        for domain, upstreams in (dependencies or DOMAIN_DEPENDENCIES).items()
    }
    unknown = {upstream for upstreams in graph.values() for upstream in upstreams} - set(graph)
    if unknown:
        raise ValueError(
            "Dependency graph references unregistered domains: "
            + ", ".join(sorted(domain.value for domain in unknown))
        )

    remaining = {domain: len(upstreams) for domain, upstreams in graph.items()}
    scheduled = [domain for domain, pending in remaining.items() if pending == 0]
    processed = 0
    while scheduled:
        current = scheduled.pop()
        processed += 1
        for domain, upstreams in graph.items():
            if current in upstreams:
                remaining[domain] -= 1
                if remaining[domain] == 0:
                    scheduled.append(domain)
    if processed != len(graph):
        raise ValueError("Domain dependency graph contains a cycle.")
    return graph


def project_dependencies(
    active_domains: Iterable[DomainId],
    dependencies: Mapping[DomainId, Iterable[DomainId]] | None = None,
) -> dict[DomainId, tuple[DomainId, ...]]:
    """Restrict the chain to the domains that are actually built.

    MVP builds cabin package and drive/energy only; the body envelope arrives as
    frozen deterministic data, so it is not a graph node. An inactive upstream must
    therefore disappear from the dependency list instead of blocking the branch
    forever.
    """

    active = {DomainId(domain) for domain in active_domains}
    graph = validate_dependency_graph(dependencies)
    unknown = active - set(graph)
    if unknown:
        raise ValueError(
            "Active domains are not part of the dependency graph: "
            + ", ".join(sorted(domain.value for domain in unknown))
        )
    return {
        domain: tuple(upstream for upstream in graph[domain] if upstream in active)
        for domain in sorted(active, key=lambda item: item.value)
    }


def ready_domains(
    state: Mapping[str, object],
    dependencies: Mapping[DomainId, Iterable[DomainId]] | None = None,
) -> tuple[DomainId, ...]:
    """Return domains whose upstreams are all processed and that have not run yet.

    "Processed" is read from ``domain_status`` keys, never from ``coverage``: an
    upstream that ends BLOCKED, UNKNOWN, or FAIL is still processed, so downstream
    branches must be dispatched and mark themselves blocked. Reading ``coverage``
    here would leave the graph waiting forever whenever an upstream fails.
    """

    graph = validate_dependency_graph(dependencies)
    processed = set((state.get("domain_status") or {}).keys())
    return tuple(
        sorted(
            (
                domain
                for domain, upstreams in graph.items()
                if domain.value not in processed
                and all(upstream.value in processed for upstream in upstreams)
            ),
            key=lambda item: item.value,
        )
    )


def upstream_failures(
    state: Mapping[str, object],
    domain: DomainId,
    dependencies: Mapping[DomainId, Iterable[DomainId]] | None = None,
) -> tuple[DomainId, ...]:
    """Return upstream domains that finished BLOCKED or FAIL."""

    graph = validate_dependency_graph(dependencies)
    statuses = state.get("domain_status") or {}
    return tuple(
        upstream
        for upstream in graph[DomainId(domain)]
        if statuses.get(upstream.value) in FAILURE_STATUSES
    )


def stalled_domains(
    state: Mapping[str, object],
    dependencies: Mapping[DomainId, Iterable[DomainId]] | None = None,
) -> tuple[DomainId, ...]:
    """Return ready domains that were dispatched in an earlier round and are still ready.

    The dispatch node records an attempt for every ready domain on each visit, so a
    domain is dispatched exactly once: on the round it is dispatched, ``attempts``
    reaches 1 and the router still needs to send it. If the next round finds the same
    domain ready again, ``attempts`` has reached 2, which means the node returned
    without writing ``domain_status``. That is a liveness violation, not a retry:
    the graph halts instead of re-dispatching forever.
    """

    graph = validate_dependency_graph(dependencies)
    attempts = state.get("dispatch_attempts") or {}
    return tuple(
        domain
        for domain in ready_domains(state, graph)
        if attempts.get(domain.value, 0) >= 2
    )


def pending_domains(
    state: Mapping[str, object],
    dependencies: Mapping[DomainId, Iterable[DomainId]] | None = None,
) -> tuple[DomainId, ...]:
    """Return domains with no recorded status yet."""

    graph = validate_dependency_graph(dependencies)
    processed = set((state.get("domain_status") or {}).keys())
    return tuple(
        sorted(
            (domain for domain in graph if domain.value not in processed),
            key=lambda item: item.value,
        )
    )


def is_complete(
    state: Mapping[str, object],
    dependencies: Mapping[DomainId, Iterable[DomainId]] | None = None,
) -> bool:
    """True when every domain in the graph has a recorded status."""

    return not pending_domains(state, dependencies)
