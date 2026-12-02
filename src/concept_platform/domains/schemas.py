"""Typed input/output contracts for a domain agent.

The handoff field lists are the executable form of §5.1: a domain may only claim
``supported`` when its own required handoff fields are present, and that check is
performed by the backend node, not by the model.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from concept_platform.agents import AgentDefinition, AgentProposal
from concept_platform.assessment_schemas import PropertyImpact
from concept_platform.domains.dependencies import DomainId
from concept_platform.domains.knowledge import RetrievalStatus
from concept_platform.domains.prompts import (
    POLICY_TEMPLATE_VERSION,
    render_system_instruction,
)

#: Handoff fields each domain must deliver; taken from the platform handoff table.
DOMAIN_HANDOFF_FIELDS: Mapping[DomainId, tuple[str, ...]] = {
    DomainId.BODY: ("envelope", "mass_delta", "crash_interfaces", "modules"),
    DomainId.COCKPIT: (
        "occupant_package",
        "ux_jobs",
        "power_demand",
        "safety_assumptions",
    ),
    DomainId.POWERTRAIN: (
        "power_torque",
        "efficiency_maps",
        "mass",
        "thermal_load",
        "energy_range_charge",
    ),
    DomainId.CHASSIS: ("mass", "dynamics_impact", "interfaces", "maturity"),
    DomainId.ADAS: ("odd", "sensors", "compute", "safety", "regulation"),
}


class DomainTaskInput(BaseModel):
    """Structured task input handed to the shared ``AgentExecutor``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    domain: DomainId
    task_query: str = Field(min_length=1)
    market: str = Field(min_length=1)
    evidence_status: RetrievalStatus
    evidence_block: str
    evidence_ids: tuple[str, ...] = ()
    model_result_ids: tuple[str, ...] = ()


class DomainProposal(AgentProposal):
    """A domain agent's proposal: envelope, delivery payload, and comparable facts.

    ``handoff`` answers "did this domain deliver what it owes" and is a free-form
    container. ``property_impacts`` answers "what did this domain say about a
    quantity" and is the only part the cost projection and the Property Agent can
    read. Without it the subgraph reports a status and a payload but no facts, and
    a consumer cannot tell "no domain reported cost" from "the runtime has no
    channel for cost" -- both look like an all-missing table.
    """

    domain: DomainId
    handoff: dict[str, Any] = Field(default_factory=dict)
    property_impacts: list[PropertyImpact] = Field(default_factory=list)


def missing_handoff_fields(domain: DomainId, handoff: Mapping[str, Any]) -> tuple[str, ...]:
    """Return required handoff fields that are absent or empty."""

    required = DOMAIN_HANDOFF_FIELDS[DomainId(domain)]
    return tuple(
        name for name in required if name not in handoff or handoff[name] in (None, "", [], {})
    )


def build_domain_agent_definition(
    domain: DomainId,
    *,
    provider_id: str,
    model_id: str,
    model_version: str,
    agent_version: str = "1.0.0",
    token_budget: int = 4096,
    timeout_seconds: float = 60.0,
) -> AgentDefinition:
    """Register one domain agent on the shared runtime, with its policy block pinned."""

    domain = DomainId(domain)
    return AgentDefinition(
        agent_id=f"domain.{domain.value}",
        version=agent_version,
        input_schema=DomainTaskInput,
        output_schema=DomainProposal,
        prompt_template_version=POLICY_TEMPLATE_VERSION,
        system_instruction=render_system_instruction(domain, DOMAIN_HANDOFF_FIELDS[domain]),
        provider_id=provider_id,
        model_id=model_id,
        model_version=model_version,
        tool_allowlist=frozenset({"request_engineering_run"}),
        context_scope=frozenset({"domain_task"}),
        token_budget=token_budget,
        timeout_seconds=timeout_seconds,
        stop_conditions=(
            "handoff fields complete or explicitly blocked",
            "every claim carries source_id or result_id",
        ),
    )
