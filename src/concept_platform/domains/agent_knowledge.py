"""Bridge ``docs/agent-knowledge`` into the knowledge interface.

The markdown packs are authored per *engineering* domain (interior, drive, energy,
ee, thermal). The subgraph speaks *car* domain IDs (cockpit, powertrain, ...). This
module is the only place that translation happens, so a rename never leaks into node
code, prompts, or output schemas.

Two decisions worth knowing when reading this file:

* Chunking is one ``##``/``###`` section per evidence item. A section is the smallest
  unit an agent can cite without losing its heading context, and the heading path is
  kept in the text so the model can see which principle it is quoting.
* E/E & Software, Thermal, and the conflict protocol are cross-cutting. They are
  stored under ``shared`` instead of being copied into every domain, and the provider
  wrapper unions them in at retrieval time.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from concept_platform.domains.dependencies import DomainId
from concept_platform.domains.knowledge import (
    ANY_MANIFEST_VERSION,
    CatalogKnowledgeProvider,
    DataClass,
    EvidenceItem,
    EvidencePack,
    KnowledgeProvider,
    RetrievalStatus,
    TrustLabel,
)

#: Catalog domain used for knowledge that applies to every domain.
SHARED_DOMAIN = "shared"

#: Knowledge pack release; see ``docs/agent-knowledge/README.md`` §4.
KNOWLEDGE_VERSION = "1.0"
KNOWLEDGE_EFFECTIVE_DATE = "2026-12-01"


@dataclass(frozen=True)
class KnowledgePack:
    """One markdown pack and where its sections belong in the subgraph."""

    filename: str
    domain_key: str
    targets: tuple[str, ...]
    title: str


#: Deliberately excludes ``README.md`` (an index), ``09-property-rubrics.md`` (the
#: property agent's rubrics, not layer-agent knowledge) and ``conflict_rules.yaml``
#: (machine-readable rules for the deterministic conflict node, not citable prose).
KNOWLEDGE_PACKS: tuple[KnowledgePack, ...] = (
    KnowledgePack("00-conflict-protocol.md", "conflict", (SHARED_DOMAIN,), "跨域冲突协议"),
    KnowledgePack("01-body-exterior.md", "body", ("body",), "Body & Exterior"),
    KnowledgePack("02-cabin-ux.md", "interior", ("cockpit",), "Cabin & UX"),
    KnowledgePack("03-chassis.md", "chassis", ("chassis",), "Chassis"),
    KnowledgePack("04-propulsion.md", "drive", ("powertrain",), "Propulsion"),
    KnowledgePack("05-energy-charging.md", "energy", ("powertrain",), "Energy & Charging"),
    KnowledgePack("06-ee-software.md", "ee", (SHARED_DOMAIN,), "E/E & Software"),
    KnowledgePack("07-thermal.md", "thermal", (SHARED_DOMAIN,), "Thermal"),
    KnowledgePack("08-adas-ad.md", "adas", ("adas",), "ADAS & AD"),
)

#: Authoring key -> subgraph domains. This is the translation table; there is no
#: second copy of it anywhere else in the codebase.
KNOWLEDGE_DOMAIN_MAP: Mapping[str, tuple[str, ...]] = {
    pack.domain_key: pack.targets for pack in KNOWLEDGE_PACKS
}

#: Which cross-cutting pack each domain should see first. File order alone would
#: give every domain the conflict protocol and nothing else, because it is the first
#: pack in the catalog. This is a deterministic preference, not a relevance score.
SHARED_DOMAIN_AFFINITY: Mapping[str, tuple[str, ...]] = {
    DomainId.BODY.value: ("conflict", "thermal"),
    DomainId.COCKPIT.value: ("conflict", "thermal", "ee"),
    DomainId.POWERTRAIN.value: ("conflict", "thermal", "ee"),
    DomainId.CHASSIS.value: ("conflict", "ee", "thermal"),
    DomainId.ADAS.value: ("conflict", "ee", "thermal"),
}

_HEADING = re.compile(r"^(#{2,3})\s+(.+)$")
_NUMBER = re.compile(r"^(\d+(?:\.\d+)*)\.?\s")


@dataclass(frozen=True)
class ParsedSection:
    """One citable section: stable id, heading path, and body text."""

    section_id: str
    heading: str
    body: str


def _section_number(title: str) -> str:
    match = _NUMBER.match(title)
    return match.group(1) if match else ""


def parse_markdown_sections(text: str) -> tuple[ParsedSection, ...]:
    """Split a pack into level-2/level-3 sections, keeping the heading path.

    A level-2 heading that only introduces level-3 subsections has no body of its
    own and is dropped, so the same paragraph is never emitted twice.
    """

    sections: list[ParsedSection] = []
    buffer: list[str] = []
    heading = ""
    number = ""
    parent = ""
    counter = 0

    def finish() -> None:
        nonlocal buffer, heading, number, counter
        body = "\n".join(buffer).strip()
        if heading and body:
            counter += 1
            sections.append(
                ParsedSection(section_id=number or f"s{counter}", heading=heading, body=body)
            )
        buffer = []

    for raw_line in text.splitlines():
        match = _HEADING.match(raw_line)
        if not match:
            buffer.append(raw_line)
            continue
        finish()
        level = len(match.group(1))
        title = match.group(2).strip()
        number = _section_number(title)
        if level == 2:
            parent = title
            heading = f"§{title}"
        else:
            heading = f"§{parent} > {title}"
    finish()
    return tuple(sections)


def load_knowledge_packs(
    base_dir: Path,
    *,
    packs: Sequence[KnowledgePack] = KNOWLEDGE_PACKS,
) -> tuple[EvidenceItem, ...]:
    """Parse every declared pack into evidence items; missing packs are an error.

    A silently skipped pack would look like "the agent found no rule", which is the
    one failure mode an evidence pipeline must never fake.
    """

    items: list[EvidenceItem] = []
    for pack in packs:
        path = base_dir / pack.filename
        if not path.is_file():
            raise FileNotFoundError(f"Knowledge pack not found: {path}")
        for section in parse_markdown_sections(path.read_text(encoding="utf-8")):
            for target in pack.targets:
                items.append(
                    EvidenceItem(
                        source_id=f"AK-{pack.domain_key}#{section.section_id}",
                        text=f"[{pack.title}] {section.heading}\n{section.body}",
                        trust_label=TrustLabel.INTERNAL,
                        data_class=DataClass.INTERNAL,
                        effective_date=KNOWLEDGE_EFFECTIVE_DATE,
                        domain=target,
                        version=KNOWLEDGE_VERSION,
                        manifest_version=ANY_MANIFEST_VERSION,
                        market=None,
                    )
                )
    return tuple(items)


def validate_knowledge_targets(
    mapping: Mapping[str, tuple[str, ...]] | None = None,
) -> None:
    """Fail fast when a pack points at a domain the subgraph does not build."""

    known = {domain.value for domain in DomainId} | {SHARED_DOMAIN}
    table = mapping if mapping is not None else KNOWLEDGE_DOMAIN_MAP
    unknown = {
        target for targets in table.values() for target in targets if target not in known
    }
    if unknown:
        raise ValueError(
            "Knowledge packs target unregistered domains: " + ", ".join(sorted(unknown))
        )


def default_knowledge_dir() -> Path:
    """Repository-relative default: ``<repo>/docs/agent-knowledge``."""

    return Path(__file__).resolve().parents[3] / "docs" / "agent-knowledge"


def _source_domain_key(source_id: str) -> str:
    """``AK-thermal#3.1`` -> ``thermal``. Source ids stay human-readable on purpose."""

    prefix, _, _ = source_id.partition("#")
    return prefix.removeprefix("AK-")


def shared_pack_keys() -> tuple[str, ...]:
    """Domain keys whose packs apply to every domain."""

    return tuple(
        pack.domain_key for pack in KNOWLEDGE_PACKS if SHARED_DOMAIN in pack.targets
    )


@dataclass(frozen=True)
class SharedKnowledgeProvider(KnowledgeProvider):
    """Union a domain's own evidence with the cross-cutting packs.

    E/E, Thermal, and the conflict protocol apply everywhere, so they are stored
    once under ``shared``. Merging here keeps ``source_id`` unique, which matters
    because the backend allowlist is built from this exact set.

    Each shared pack is queried through its own provider and contributes at most one
    item. Querying the whole shared catalog with ``top_k`` would hand back only the
    conflict protocol: that catalog truncates by file order before any ranking, and
    the protocol is the first pack. ``shared_quota`` reserves slots instead, and
    ``SHARED_DOMAIN_AFFINITY`` decides which packs compete for them.
    """

    inner: KnowledgeProvider
    shared_providers: Mapping[str, KnowledgeProvider]
    shared_domain: str = SHARED_DOMAIN
    shared_quota: int = 2

    def _shared_items(
        self,
        query: str,
        *,
        domain: str,
        allowed_classes: frozenset[DataClass],
        market: str,
        manifest_version: str,
        limit: int,
        as_of: str | None,
    ) -> tuple[EvidenceItem, ...]:
        order = SHARED_DOMAIN_AFFINITY.get(domain, shared_pack_keys())
        picked: list[EvidenceItem] = []
        for key in order:
            provider = self.shared_providers.get(key)
            if provider is None:
                continue
            pack = provider.retrieve(
                query=query,
                domain=self.shared_domain,
                allowed_classes=allowed_classes,
                market=market,
                manifest_version=manifest_version,
                top_k=1,
                as_of=as_of,
            )
            if pack.items:
                picked.append(pack.items[0])
            if len(picked) >= limit:
                break
        return tuple(picked)

    def retrieve(
        self,
        query: str,
        *,
        domain: str,
        allowed_classes: frozenset[DataClass],
        market: str,
        manifest_version: str,
        top_k: int = 6,
        as_of: str | None = None,
    ) -> EvidencePack:
        if domain == self.shared_domain:
            return self.inner.retrieve(
                query=query,
                domain=domain,
                allowed_classes=allowed_classes,
                market=market,
                manifest_version=manifest_version,
                top_k=top_k,
                as_of=as_of,
            )

        quota = min(self.shared_quota, top_k - 1) if top_k > 1 else 0
        own = self.inner.retrieve(
            query=query,
            domain=domain,
            allowed_classes=allowed_classes,
            market=market,
            manifest_version=manifest_version,
            top_k=top_k - quota,
            as_of=as_of,
        )
        if quota == 0:
            return own
        shared_items = self._shared_items(
            query,
            domain=domain,
            allowed_classes=allowed_classes,
            market=market,
            manifest_version=manifest_version,
            limit=quota,
            as_of=as_of,
        )
        merged: list[EvidenceItem] = list(own.items)
        seen = {item.source_id for item in merged}
        for item in shared_items:
            if item.source_id in seen:
                continue
            merged.append(item)
            seen.add(item.source_id)
        status = (
            RetrievalStatus.DISABLED
            if own.status == RetrievalStatus.DISABLED and not shared_items
            else RetrievalStatus.ENABLED
        )
        return EvidencePack(status=status, items=tuple(merged[:top_k]), query=query)


def build_agent_knowledge_provider(
    base_dir: Path | None = None,
    *,
    with_shared: bool = True,
    catalog: Sequence[EvidenceItem] | None = None,
) -> KnowledgeProvider:
    """Build the provider used by MVP domain nodes.

    Pass ``catalog`` to reuse an already parsed catalog (tests, warm start). When
    ``with_shared`` is true the result also serves E/E, Thermal and the conflict
    protocol, so a cockpit node still sees the thermal constraint it must hand over.
    """

    validate_knowledge_targets()
    items = (
        tuple(catalog)
        if catalog is not None
        else load_knowledge_packs(base_dir or default_knowledge_dir())
    )
    provider: KnowledgeProvider = CatalogKnowledgeProvider(catalog=items)
    if not with_shared:
        return provider
    shared_providers = {
        key: CatalogKnowledgeProvider(
            catalog=tuple(
                item
                for item in items
                if item.domain == SHARED_DOMAIN
                and _source_domain_key(item.source_id) == key
            )
        )
        for key in shared_pack_keys()
    }
    return SharedKnowledgeProvider(inner=provider, shared_providers=shared_providers)
