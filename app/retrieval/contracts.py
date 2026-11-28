"""Values shared by ProofVault retrieval strategies."""

from dataclasses import dataclass
from uuid import UUID

from app.schemas.entry import EntryKind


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
