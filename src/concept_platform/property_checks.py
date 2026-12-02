"""On-demand property check tool with detailed, versioned output."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from concept_platform.artifacts import ArtifactStore
from concept_platform.engineering_knowledge import PROPERTY_RUBRICS
from concept_platform.state import NodeStatus, RunState

PropertyNode = Callable[[RunState], Awaitable[Mapping[str, Any]]]


@dataclass(frozen=True)
class PropertyCheckOutcome:
    status: NodeStatus
    artifact_ref: str | None
    report: dict[str, Any] | None
    reason: str | None = None


class PropertyCheckService:
    def __init__(
        self,
        *,
        artifact_store: ArtifactStore,
        property_nodes: Mapping[str, PropertyNode],
        property_ids: Sequence[str] | None = None,
    ) -> None:
        if not property_nodes:
            raise ValueError("At least one property agent node is required.")
        selected = tuple(property_ids or property_nodes)
        unknown = set(selected) - set(PROPERTY_RUBRICS)
        if unknown:
            raise ValueError("Unregistered property IDs: " + ", ".join(sorted(unknown)))
        missing_nodes = set(selected) - set(property_nodes)
        if missing_nodes:
            raise ValueError("Missing property agent nodes: " + ", ".join(sorted(missing_nodes)))
        self._artifacts = artifact_store
        self._nodes = property_nodes
        self._property_ids = selected

    async def evaluate(self, state: RunState) -> PropertyCheckOutcome:
        requested = state["coverage"].get("property_check_request")
        selected = self._property_ids
        if isinstance(requested, str) and requested:
            if requested not in self._property_ids:
                return PropertyCheckOutcome(
                    NodeStatus.BLOCKED, None, None, f"Unavailable property check: {requested}"
                )
            selected = (requested,)

        results = await asyncio.gather(
            *(self._run_property(state, property_id) for property_id in selected)
        )
        records: list[dict[str, Any]] = []
        status = NodeStatus.SUPPORTED
        for property_id, patch in zip(selected, results):
            node_status = patch.get("node_status", {}).get("property_agent", NodeStatus.UNKNOWN)
            if node_status in (NodeStatus.BLOCKED, NodeStatus.FAIL):
                status = node_status
            trace = patch.get("coverage", {}).get("property_agent_trace") or {}
            records.append(
                {
                    "property_id": property_id,
                    "property_name": PROPERTY_RUBRICS[property_id].property_name,
                    "objective": PROPERTY_RUBRICS[property_id].objective,
                    "evaluation_dimensions": list(
                        PROPERTY_RUBRICS[property_id].evaluation_dimensions
                    ),
                    "required_evidence": list(PROPERTY_RUBRICS[property_id].required_evidence),
                    "status": node_status.value,
                    "trace": trace,
                }
            )
        verdict_counts: dict[str, int] = {}
        for record in records:
            verdict = str(record["trace"].get("rubric_result") or "UNKNOWN")
            verdict_counts[verdict] = verdict_counts.get(verdict, 0) + 1
        report = {
            "run_id": state["run_id"],
            "brief_version": state["brief_version"],
            "context_manifest_hash": state["context_manifest_hash"],
            "property_count": len(records),
            "verdict_counts": verdict_counts,
            "records": records,
        }
        payload = {
            "artifact_kind": "property_check_report",
            "run_id": state["run_id"],
            "project_id": state["coverage"].get("project_id"),
            "concept_id": state["coverage"].get("concept_id"),
            "brief_version": state["brief_version"],
            "context_manifest_hash": state["context_manifest_hash"],
            "report": report,
        }
        artifact_ref = await self._artifacts.put_json(payload)
        return PropertyCheckOutcome(status, artifact_ref, report)

    async def _run_property(self, state: RunState, property_id: str) -> Mapping[str, Any]:
        child_state: RunState = {
            **state,
            "node_status": {**state["node_status"]},
            "coverage": {
                **state["coverage"],
                "property_id": property_id,
            },
        }
        return await self._nodes[property_id](child_state)


def make_property_check_node(service: PropertyCheckService):
    async def property_check_node(state: RunState) -> dict[str, Any]:
        result = await service.evaluate(state)
        coverage: dict[str, Any] = {"user_tool_request": None}
        if result.artifact_ref is None:
            coverage["property_check_error"] = result.reason
            return {
                "node_status": {"property_check": result.status},
                "coverage": coverage,
            }
        coverage.update(
            {
                "property_check_report_ref": result.artifact_ref,
                "property_check_summary": result.report["verdict_counts"]
                if result.report
                else {},
                "property_check_count": len(result.report["records"]) if result.report else 0,
            }
        )
        return {
            "node_status": {"property_check": result.status},
            "result_ids": [result.artifact_ref],
            "coverage": coverage,
        }

    return property_check_node
