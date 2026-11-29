"""Owner-scoped lexical retrieval using PostgreSQL full-text search."""

from uuid import UUID

from sqlalchemy import Float, func, select
from sqlalchemy.orm import Session

from app.models.entry import Entry
from app.retrieval.contracts import RankedHit, SearchFilters


class PostgresFullTextRetriever:
    """Rank owner entries by matches in their title, statement, and topic."""

    def retrieve(
        self,
        session: Session,
        *,
        owner_id: UUID,
        query: str,
        limit: int,
        filters: SearchFilters = SearchFilters(),
    ) -> list[RankedHit]:
        """Return ranked text matches regardless of embedding status."""
        if limit < 1:
            raise ValueError("Candidate limit must be positive")

        tsquery = func.websearch_to_tsquery("pg_catalog.english", query)
        score = func.ts_rank_cd(Entry.search_vector, tsquery, type_=Float).label(
            "lexical_score"
        )
        statement = select(Entry.id, score).where(
            Entry.owner_id == owner_id,
            Entry.search_vector.bool_op("@@")(tsquery),
        )
        if filters.course_id is not None:
            statement = statement.where(Entry.course_id == filters.course_id)
        if filters.kind is not None:
            statement = statement.where(Entry.kind == filters.kind.value)
        if filters.topic is not None:
            statement = statement.where(Entry.topic == filters.topic)

        statement = statement.order_by(score.desc(), Entry.id.asc()).limit(limit)
        return [
            RankedHit(entry_id=entry_id, rank=rank, score=lexical_score)
            for rank, (entry_id, lexical_score) in enumerate(
                session.execute(statement), start=1
            )
        ]
