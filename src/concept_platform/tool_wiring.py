"""Factory for wiring the completed check tools into build_graph(node_overrides=...)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from concept_platform.artifacts import ArtifactStore
from concept_platform.property_checks import PropertyCheckService, PropertyNode, make_property_check_node
from concept_platform.rule_checks import (
    ConflictCheckService,
    ConflictRuleEngine,
    RuleCheckService,
    make_conflict_check_node,
    make_rule_check_node,
)


def build_check_overrides(
    *,
    artifact_store: ArtifactStore,
    rule_file: Path | None = None,
    property_nodes: Mapping[str, PropertyNode] | None = None,
    property_ids: tuple[str, ...] | None = None,
) -> dict[str, Callable[..., Any]]:
    engine = ConflictRuleEngine.from_file(rule_file)
    overrides: dict[str, Callable[..., Any]] = {
        "conflict_check": make_conflict_check_node(
            ConflictCheckService(engine=engine, artifact_store=artifact_store)
        ),
        "rule_check": make_rule_check_node(
            RuleCheckService(engine=engine, artifact_store=artifact_store)
        ),
    }
    if property_nodes:
        overrides["property_check"] = make_property_check_node(
            PropertyCheckService(
                artifact_store=artifact_store,
                property_nodes=property_nodes,
                property_ids=property_ids,
            )
        )
    return overrides
