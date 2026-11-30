"""Run a search and load the entry details for the resulting ranking."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from time import perf_counter
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.embeddings import (
    EmbeddingProvider,
    EmbeddingProviderError,
    InvalidEmbeddingResponseError,
)
from app.models.course import Course
from app.models.entry import Entry
from app.retrieval.contracts import (
    LexicalRetriever,
    RankedHit,
    SearchFilters,
    SearchMatch,
    SearchMode,
    SemanticRetriever,
)
from app.retrieval.rrf import fuse_rankings
from app.schemas.entry import EntryIndexStatus, EntryKind


logger = logging.getLogger(__name__)

MAX_SEARCH_LIMIT = 20


class SearchUnavailableError(Exception):
    """Query embedding failed for a search that requires it."""


@dataclass(frozen=True)
class SearchResult:
    rank: int
    entry_id: UUID
    title: str
    kind: EntryKind
    statement: str
    course_id: UUID | None
    course_name: str | None
    topic: str | None
    index_status: EntryIndexStatus
    semantic: RankedHit | None
    lexical: RankedHit | None
    rrf_score: float | None


class SearchService:
    def __init__(
        self,
        *,
        embedding_provider: EmbeddingProvider,
        semantic_retriever: SemanticRetriever,
        lexical_retriever: LexicalRetriever,
    ) -> None:
        self._embedding_provider = embedding_provider
        self._semantic_retriever = semantic_retriever
        self._lexical_retriever = lexical_retriever

#This funciton searches an owner's library using a fresh, caller-managed session. It takes in the session, owner_id, query, search mode (semantic, lexical, or hybrid), limit for the number of results, and optional filters. It returns a list of SearchResult objects containing the details of the matching entries. The function handles embedding generation, semantic and lexical retrieval, ranking fusion (if hybrid mode is used), and hydration of entry details. It also logs metrics related to the search process and raises appropriate exceptions for errors encountered during the search.

    def search(
        self,
        session: Session,
        *,
        owner_id: UUID,
        query: str,
        mode: SearchMode,
        limit: int,
        filters: SearchFilters = SearchFilters(),
    ) -> list[SearchResult]:
        """Search an owner's library using a fresh, caller-managed session."""
        mode = SearchMode(mode)
        if not 1 <= limit <= MAX_SEARCH_LIMIT:
            raise ValueError(f"Search limit must be between 1 and {MAX_SEARCH_LIMIT}")

        started = perf_counter()
        metrics: dict[str, str | float | int | None] = {
            "search_mode": mode.value,
            "search_limit": limit,
        }
        candidate_limit = limit
        if mode is SearchMode.HYBRID:
            candidate_limit = min(100, max(20, 5 * limit))
        semantic_hits: list[RankedHit] = []
        lexical_hits: list[RankedHit] = []

        try:
            if mode is not SearchMode.LEXICAL:
                provider = self._embedding_provider
                embedding_started = perf_counter()
                try:
                    batch = provider.embed_query(query)
                finally:
                    metrics["query_embedding_ms"] = _elapsed_ms(embedding_started)
                metrics["query_embedding_tokens"] = batch.total_tokens
                if len(batch.embeddings) != 1 or not any(batch.embeddings[0]):
                    raise InvalidEmbeddingResponseError(
                        "Search requires one nonzero query embedding"
                    )

                semantic_started = perf_counter()
                semantic_hits = self._semantic_retriever.retrieve(
                    session,
                    owner_id=owner_id,
                    query_embedding=batch.embeddings[0],
                    provider=provider.name,
                    model=provider.model,
                    filters=filters,
                    limit=candidate_limit,
                )
                metrics["semantic_retrieval_ms"] = _elapsed_ms(semantic_started)
                metrics["semantic_candidate_count"] = len(semantic_hits)

            if mode is not SearchMode.SEMANTIC:
                lexical_started = perf_counter()
                lexical_hits = self._lexical_retriever.retrieve(
                    session,
                    owner_id=owner_id,
                    query=query,
                    filters=filters,
                    limit=candidate_limit,
                )
                metrics["lexical_retrieval_ms"] = _elapsed_ms(lexical_started)
                metrics["lexical_candidate_count"] = len(lexical_hits)

            if mode is SearchMode.HYBRID:
                fusion_started = perf_counter()
                matches = fuse_rankings(semantic_hits, lexical_hits)
                metrics["fusion_ms"] = _elapsed_ms(fusion_started)
            elif mode is SearchMode.SEMANTIC:
                matches = [
                    SearchMatch(hit.entry_id, semantic=hit) for hit in semantic_hits
                ]
            else:
                matches = [
                    SearchMatch(hit.entry_id, lexical=hit) for hit in lexical_hits
                ]

            hydration_started = perf_counter()
            results = _hydrate_results(
                session, owner_id=owner_id, matches=matches[:limit], filters=filters
            )
            metrics["entry_hydration_ms"] = _elapsed_ms(hydration_started)
            metrics["search_result_count"] = len(results)
            return results
        except EmbeddingProviderError:
            metrics["search_failure_category"] = "query_embedding"
            raise SearchUnavailableError(
                "Semantic search is temporarily unavailable"
            ) from None
        except SQLAlchemyError:
            metrics["search_failure_category"] = "database"
            raise
        finally:
            metrics["search_duration_ms"] = _elapsed_ms(started)
            logger.info("Search finished", extra=metrics)

#This function hydrates the search results by fetching the entry details from the database for the given matches. It takes in the session, owner_id, matches (list of SearchMatch), and filters. It constructs a SQL query to retrieve the relevant entry details, applies any filters, and returns a list of SearchResult objects containing the hydrated entry information along with their ranks and scores. If no matches are found, it returns an empty list.

def _hydrate_results(
    session: Session,
    *,
    owner_id: UUID,
    matches: Sequence[SearchMatch],
    filters: SearchFilters,
) -> list[SearchResult]:
    if not matches:
        return []

    statement = (
        select(
            Entry.id,
            Entry.title,
            Entry.kind,
            Entry.statement,
            Entry.course_id,
            Course.name.label("course_name"),
            Entry.topic,
            Entry.index_status,
        )
        .outerjoin(
            Course, and_(Course.id == Entry.course_id, Course.owner_id == Entry.owner_id)
        )
        .where(
            Entry.owner_id == owner_id,
            Entry.id.in_([match.entry_id for match in matches]),
        )
    )
    if filters.course_id is not None:
        statement = statement.where(Entry.course_id == filters.course_id)
    if filters.kind is not None:
        statement = statement.where(Entry.kind == filters.kind.value)
    if filters.topic is not None:
        statement = statement.where(Entry.topic == filters.topic)

    rows: dict[UUID, RowMapping] = {
        row["id"]: row for row in session.execute(statement).mappings()
    }
    results: list[SearchResult] = []
    for match in matches:
        row = rows.get(match.entry_id)
        if row is None:
            continue
        results.append(
            SearchResult(
                rank=len(results) + 1,
                entry_id=match.entry_id,
                title=row["title"],
                kind=EntryKind(row["kind"]),
                statement=row["statement"],
                course_id=row["course_id"],
                course_name=row["course_name"],
                topic=row["topic"],
                index_status=EntryIndexStatus(row["index_status"]),
                semantic=match.semantic,
                lexical=match.lexical,
                rrf_score=match.rrf_score,
            )
        )
    return results


def _elapsed_ms(started: float) -> float:
    return round((perf_counter() - started) * 1_000, 3)
