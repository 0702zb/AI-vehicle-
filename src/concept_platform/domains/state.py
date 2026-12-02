"""Control-plane state contract for the five-domain Layer Agent subgraph.

Deliberately narrower than the platform ``RunState``: the subgraph knows a frozen
concept version, the input manifest, the retrieval query, and identifier maps. It
never carries evidence prose, proposals, or engineering values.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from concept_platform.state import NodeStatus, merge_mappings


class DomainGraphState(TypedDict):
    """LangGraph state for the domain subgraph.

    The three mapping fields carry an explicit reducer: parallel ``Send`` fan-out
    would otherwise let the last branch overwrite the whole mapping and silently
    drop the other domains' results.
    """

    project_id: str
    concept_id: str
    concept_version: str
    context_manifest_hash: str
    task_query: str
    market: str
    model_versions: Annotated[dict[str, str], merge_mappings]
    domain_status: Annotated[dict[str, NodeStatus], merge_mappings]
    domain_output_refs: Annotated[dict[str, list[str]], merge_mappings]
    #: Comparable facts per domain, not prose. The cost projection and the Property
    #: Agent read this; without it the subgraph hands over a status and a payload
    #: but nothing a consumer can evaluate.
    domain_assessments: Annotated[dict[str, dict[str, Any]], merge_mappings]
    coverage: Annotated[dict[str, bool], merge_mappings]
    dispatch_attempts: Annotated[dict[str, int], merge_mappings]


class DomainStateModel(BaseModel):
    """Pydantic v2 boundary validator for queue payloads and checkpoints."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    project_id: str = Field(min_length=1)
    concept_id: str = Field(min_length=1)
    concept_version: str = Field(min_length=1)
    context_manifest_hash: str = Field(min_length=1)
    task_query: str = Field(min_length=1)
    market: str = Field(min_length=1)
    model_versions: dict[str, str]
    domain_status: dict[str, NodeStatus]
    domain_output_refs: dict[str, list[str]]
    # Default empty so a payload queued before this field existed still validates.
    domain_assessments: dict[str, dict[str, Any]] = Field(default_factory=dict)
    coverage: dict[str, bool]
    dispatch_attempts: dict[str, int]


def validate_domain_state(value: Mapping[str, object]) -> DomainGraphState:
    """Validate an incoming payload and return the exact subgraph state shape."""

    validated = DomainStateModel.model_validate(value)
    return validated.model_dump()  # type: ignore[return-value]


def initial_domain_state(
    *,
    project_id: str,
    concept_id: str,
    concept_version: str,
    context_manifest_hash: str,
    task_query: str,
    market: str,
    model_versions: Mapping[str, str] | None = None,
) -> DomainGraphState:
    """Build the state an Orchestrator hands to the subgraph (§4.4 contract)."""

    return {
        "project_id": project_id,
        "concept_id": concept_id,
        "concept_version": concept_version,
        "context_manifest_hash": context_manifest_hash,
        "task_query": task_query,
        "market": market,
        "model_versions": dict(model_versions or {}),
        "domain_status": {},
        "domain_output_refs": {},
        "domain_assessments": {},
        "coverage": {},
        "dispatch_attempts": {},
    }
