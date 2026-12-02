"""Contract tests for the docs/agent-knowledge bridge."""

from __future__ import annotations

from pathlib import Path

import pytest

from concept_platform.domains.agent_knowledge import (
    KNOWLEDGE_DOMAIN_MAP,
    KNOWLEDGE_EFFECTIVE_DATE,
    KNOWLEDGE_PACKS,
    SHARED_DOMAIN,
    build_agent_knowledge_provider,
    default_knowledge_dir,
    load_knowledge_packs,
    parse_markdown_sections,
    validate_knowledge_targets,
)
from concept_platform.domains.dependencies import DomainId
from concept_platform.domains.knowledge import ANY_MANIFEST_VERSION, DataClass

MANIFEST = "sha256:" + "a" * 64
CLASSES = frozenset({DataClass.PUBLIC, DataClass.INTERNAL})


def retrieve(domain: str, top_k: int = 6):
    provider = build_agent_knowledge_provider()
    return provider.retrieve(
        query="C 级纯电 SUV 概念",
        domain=domain,
        allowed_classes=CLASSES,
        market="CN",
        manifest_version=MANIFEST,
        top_k=top_k,
    )


def test_authoring_domains_map_to_the_subgraph_domains() -> None:
    assert KNOWLEDGE_DOMAIN_MAP["interior"] == ("cockpit",)
    assert KNOWLEDGE_DOMAIN_MAP["drive"] == ("powertrain",)
    assert KNOWLEDGE_DOMAIN_MAP["energy"] == ("powertrain",)
    assert KNOWLEDGE_DOMAIN_MAP["ee"] == (SHARED_DOMAIN,)
    assert KNOWLEDGE_DOMAIN_MAP["thermal"] == (SHARED_DOMAIN,)

    known = {domain.value for domain in DomainId} | {SHARED_DOMAIN}
    assert {target for targets in KNOWLEDGE_DOMAIN_MAP.values() for target in targets} <= known
    validate_knowledge_targets()


def test_a_pack_pointing_at_an_unbuilt_domain_is_rejected() -> None:
    with pytest.raises(ValueError, match="unregistered domains"):
        validate_knowledge_targets({"interior": ("cabin",)})


def test_property_rubrics_and_the_index_stay_out_of_layer_evidence() -> None:
    names = {pack.filename for pack in KNOWLEDGE_PACKS}

    assert "09-property-rubrics.md" not in names
    assert "README.md" not in names
    assert "conflict_rules.yaml" not in names


def test_sections_keep_their_numbering_and_heading_path() -> None:
    sections = parse_markdown_sections(
        "## 2 核心设计原则\n\n前言\n\n### 2.1 载荷路径\n\n正文\n"
    )

    assert [section.section_id for section in sections] == ["2", "2.1"]
    assert sections[1].heading == "§2 核心设计原则 > 2.1 载荷路径"
    assert sections[1].body == "正文"


def test_real_packs_produce_unique_citable_items() -> None:
    items = load_knowledge_packs(default_knowledge_dir())
    source_ids = [item.source_id for item in items]

    assert len(items) > 100
    assert len(source_ids) == len(set(source_ids))
    assert "AK-thermal#1" in source_ids
    assert "AK-interior#1" in source_ids
    assert {item.manifest_version for item in items} == {ANY_MANIFEST_VERSION}
    assert {item.effective_date for item in items} == {KNOWLEDGE_EFFECTIVE_DATE}
    assert {item.data_class for item in items} == {DataClass.INTERNAL}


def test_static_knowledge_is_not_dropped_by_a_snapshot_mismatch() -> None:
    pack = retrieve("cockpit")

    assert pack.items
    assert all(item.manifest_version == ANY_MANIFEST_VERSION for item in pack.items)


def test_cross_cutting_packs_take_a_reserved_share() -> None:
    pack = retrieve("cockpit")
    shared = [item for item in pack.items if item.domain == SHARED_DOMAIN]

    assert len(shared) == 2
    assert shared[0].source_id.startswith("AK-conflict#")
    assert shared[1].source_id.startswith("AK-thermal#")


def test_affinity_decides_which_shared_packs_win() -> None:
    adas = [item for item in retrieve("adas").items if item.domain == SHARED_DOMAIN]

    assert adas[0].source_id.startswith("AK-conflict#")
    assert adas[1].source_id.startswith("AK-ee#")


def test_a_domain_never_receives_another_domains_local_rules() -> None:
    pack = retrieve("chassis")
    local = [item for item in pack.items if item.domain != SHARED_DOMAIN]

    assert local
    assert {item.domain for item in local} == {"chassis"}


def test_a_missing_pack_fails_loudly(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="Knowledge pack not found"):
        load_knowledge_packs(tmp_path)
