"""The single external knowledge-base interface for every domain agent.

One method returns one evidence pack. Retrieval-side filtering (classification,
market, effective date, frozen manifest) happens here, never inside the prompt and
never by asking the model to ignore what it can see.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum


class TrustLabel(StrEnum):
    """Where an evidence item comes from, as approved by the evidence owner."""

    QUALIFIED = "qualified"
    INTERNAL = "internal"
    EXTERNAL = "external"


class DataClass(StrEnum):
    """Classification used for retrieval authorization."""

    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


class RetrievalStatus(StrEnum):
    ENABLED = "enabled"
    DISABLED = "disabled"
    DEGRADED = "degraded"


#: Sentinel for catalog entries that are static domain knowledge rather than the
#: result of one frozen run. Static knowledge does not become stale when the input
#: manifest changes, so it must not be filtered out by a snapshot mismatch.
ANY_MANIFEST_VERSION = "*"


@dataclass(frozen=True)
class EvidenceItem:
    """One traceable knowledge fragment; every field is required and immutable."""

    source_id: str
    text: str
    trust_label: TrustLabel
    data_class: DataClass
    effective_date: str
    domain: str
    version: str
    manifest_version: str
    market: str | None = None


@dataclass(frozen=True)
class EvidencePack:
    """Everything a domain agent may cite from this run."""

    status: RetrievalStatus
    items: tuple[EvidenceItem, ...] = ()
    query: str = ""

    @property
    def source_ids(self) -> frozenset[str]:
        return frozenset(item.source_id for item in self.items)

    def allowlist(self) -> dict[str, str]:
        """Map of citable ``source_id -> version`` for backend reference checks."""

        return {item.source_id: item.version for item in self.items}


class KnowledgeProvider(ABC):
    """The only external knowledge interface. Swap implementations, not schemas."""

    @abstractmethod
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
    ) -> EvidencePack: ...


class NullKnowledgeProvider(KnowledgeProvider):
    """Phase-one empty implementation: agents run on the hard-coded prompt only."""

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
        return EvidencePack(status=RetrievalStatus.DISABLED, query=query)


@dataclass(frozen=True)
class CatalogKnowledgeProvider(KnowledgeProvider):
    """In-memory catalog for development and contract tests.

    It applies the same policy a production vector store or knowledge graph must
    apply: frozen manifest, domain scope, classification ceiling, market
    applicability, and effective-date cut-off. It is not a retrieval ranking model.
    """

    catalog: Sequence[EvidenceItem] = field(default_factory=tuple)
    max_top_k: int = 20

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
        if top_k < 1 or top_k > self.max_top_k:
            raise ValueError(f"top_k must be between 1 and {self.max_top_k}.")
        cutoff = as_of or date.today().isoformat()
        selected: list[EvidenceItem] = []
        for item in self.catalog:
            if item.manifest_version not in (manifest_version, ANY_MANIFEST_VERSION):
                continue
            if item.domain != domain:
                continue
            if item.data_class not in allowed_classes:
                continue
            if item.market is not None and item.market != market:
                continue
            if item.effective_date > cutoff:
                continue
            selected.append(item)
            if len(selected) == top_k:
                break
        if not selected:
            return EvidencePack(status=RetrievalStatus.ENABLED, query=query)
        return EvidencePack(status=RetrievalStatus.ENABLED, items=tuple(selected), query=query)


def build_knowledge_provider(
    catalog: Iterable[EvidenceItem] | None = None,
) -> KnowledgeProvider:
    """The only switch point: replace the body when a real knowledge base arrives.

    Agents, prompts, and output schemas stay untouched, which is the whole point of
    keeping retrieval behind this interface.
    """

    if catalog is None:
        return NullKnowledgeProvider()
    return CatalogKnowledgeProvider(catalog=tuple(catalog))
