"""Values shared by ProofVault retrieval strategies."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from sqlalchemy.orm import Session

from app.schemas.entry import EntryKind


class SearchMode(StrEnum):
    SEMANTIC = "semantic"
    LEXICAL = "lexical"
    HYBRID = "hybrid"


@dataclass(frozen=True)
class SearchFilters:
    """Optional exact matches on entry metadata."""

    course_id: UUID | None = None
    kind: EntryKind | None = None
    topic: str | None = None


@dataclass(frozen=True)
class RankedHit:
    """An entry ID with a one-based rank and a retriever-specific score."""

    entry_id: UUID
    rank: int
    score: float


@dataclass(frozen=True)
class SearchMatch:
    """Ranking metadata for an entry before its details are loaded."""

    entry_id: UUID
    semantic: RankedHit | None = None
    lexical: RankedHit | None = None
    rrf_score: float | None = None


class SemanticRetriever(Protocol):
    def retrieve(
        self,
        session: Session,
        *,
        owner_id: UUID,
        query_embedding: Sequence[float],
        provider: str,
        model: str,
        limit: int,
        filters: SearchFilters,
    ) -> list[RankedHit]: ...


class LexicalRetriever(Protocol):
    def retrieve(
        self,
        session: Session,
        *,
        owner_id: UUID,
        query: str,
        limit: int,
        filters: SearchFilters,
    ) -> list[RankedHit]: ...
