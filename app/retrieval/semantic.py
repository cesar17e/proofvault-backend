"""Owner-scoped exact cosine retrieval over indexed statements."""

import math
from collections.abc import Sequence
from uuid import UUID

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import Float, cast, func, select
from sqlalchemy.orm import Session

from app.embeddings import EMBEDDING_DIMENSIONS
from app.models.entry import Entry
from app.models.entry_embedding import EntryEmbedding
from app.retrieval.contracts import RankedHit, SearchFilters
from app.schemas.entry import EntryIndexStatus


class _ExtensionVector(VECTOR):
    """A vector cast resolved in the schema used by the Alembic migration."""

    cache_ok = True

    def get_col_spec(self, **kw):
        return f"extensions.{super().get_col_spec(**kw)}"


class PgvectorSemanticRetriever:
    """Rank the current statement embeddings for a single owner."""

    def retrieve(
        self,
        session: Session,
        *,
        owner_id: UUID,
        query_embedding: Sequence[float],
        provider: str,
        model: str,
        limit: int,
        filters: SearchFilters = SearchFilters(),
    ) -> list[RankedHit]:
        """Return the closest entries to a previously generated query vector."""
        if len(query_embedding) != EMBEDDING_DIMENSIONS or not all(
            math.isfinite(value) for value in query_embedding
        ):
            raise ValueError(
                f"Query embedding must have {EMBEDDING_DIMENSIONS} finite values"
            )
        if not any(query_embedding):
            raise ValueError("Cosine distance requires a nonzero query embedding")
        if limit < 1:
            raise ValueError("Candidate limit must be positive")

        query_vector = cast(query_embedding, _ExtensionVector(EMBEDDING_DIMENSIONS))
        # Qualifying both the cast and the operator avoids relying on search_path.
        distance = EntryEmbedding.embedding.op(
            "OPERATOR(extensions.<=>)", return_type=Float()
        )(query_vector).label("distance")
        statement = (
            select(Entry.id, distance)
            .join(EntryEmbedding, EntryEmbedding.entry_id == Entry.id)
            .where(
                Entry.owner_id == owner_id,
                Entry.index_status == EntryIndexStatus.READY.value,
                EntryEmbedding.provider == provider,
                EntryEmbedding.model == model,
                # Cosine distance is undefined for a stored zero vector.
                func.extensions.vector_norm(EntryEmbedding.embedding) > 0,
            )
        )
        if filters.course_id is not None:
            statement = statement.where(Entry.course_id == filters.course_id)
        if filters.kind is not None:
            statement = statement.where(Entry.kind == filters.kind.value)
        if filters.topic is not None:
            statement = statement.where(Entry.topic == filters.topic)

        statement = statement.order_by(distance.asc(), Entry.id.asc()).limit(limit)
        return [
            RankedHit(entry_id=entry_id, rank=rank, score=1.0 - cosine_distance)
            for rank, (entry_id, cosine_distance) in enumerate(
                session.execute(statement), start=1
            )
        ]
