from unittest.mock import MagicMock
from uuid import UUID

import pytest
from sqlalchemy.dialects.postgresql.psycopg import dialect as psycopg_dialect
from sqlalchemy.orm import Session

from app.embeddings import EMBEDDING_DIMENSIONS
from app.retrieval.contracts import RankedHit, SearchFilters
from app.retrieval.semantic import PgvectorSemanticRetriever
from app.schemas.entry import EntryKind


OWNER_ID = UUID(int=1)
COURSE_ID = UUID(int=2)
FIRST_ENTRY_ID = UUID(int=3)
SECOND_ENTRY_ID = UUID(int=4)
QUERY_VECTOR = (1.0,) + (0.0,) * (EMBEDDING_DIMENSIONS - 1)


def test_semantic_query_scopes_eligible_rows_before_top_k() -> None:
    session = MagicMock(spec=Session)
    session.execute.return_value = []

    hits = PgvectorSemanticRetriever().retrieve(
        session,
        owner_id=OWNER_ID,
        query_embedding=QUERY_VECTOR,
        provider="voyage",
        model="voyage-4",
        filters=SearchFilters(course_id=COURSE_ID, kind=EntryKind.LEMMA, topic="Limits"),
        limit=5,
    )

    session.execute.assert_called_once()
    statement = session.execute.call_args.args[0]
    compiled = statement.compile(dialect=psycopg_dialect())
    sql = " ".join(str(compiled).split())

    assert hits == []
    assert tuple(statement.selected_columns.keys()) == ("id", "distance")
    assert "OPERATOR(extensions.<=>) CAST(" in sql
    assert "AS extensions.VECTOR(1024)) AS distance" in sql
    assert (
        "JOIN proofvault.entry_embeddings ON "
        "proofvault.entry_embeddings.entry_id = proofvault.entries.id"
    ) in sql
    assert "WHERE proofvault.entries.owner_id = " in sql
    assert "AND proofvault.entries.index_status = " in sql
    assert "AND proofvault.entry_embeddings.provider = " in sql
    assert "AND proofvault.entry_embeddings.model = " in sql
    assert "AND extensions.vector_norm(proofvault.entry_embeddings.embedding) > " in sql
    assert "AND proofvault.entries.course_id = " in sql
    assert "AND proofvault.entries.kind = " in sql
    assert "AND proofvault.entries.topic = " in sql
    assert "ORDER BY distance ASC, proofvault.entries.id ASC LIMIT " in sql
    assert compiled.params == {
        "param_1": QUERY_VECTOR,
        "owner_id_1": OWNER_ID,
        "index_status_1": "ready",
        "provider_1": "voyage",
        "model_1": "voyage-4",
        "vector_norm_1": 0,
        "course_id_1": COURSE_ID,
        "kind_1": "lemma",
        "topic_1": "Limits",
        "param_2": 5,
    }


def test_semantic_hits_keep_database_order_and_convert_distance_to_similarity() -> None:
    session = MagicMock(spec=Session)
    session.execute.return_value = [(SECOND_ENTRY_ID, 0.25), (FIRST_ENTRY_ID, 1.5)]

    hits = PgvectorSemanticRetriever().retrieve(
        session,
        owner_id=OWNER_ID,
        query_embedding=QUERY_VECTOR,
        provider="voyage",
        model="voyage-4",
        limit=2,
    )

    assert hits == [
        RankedHit(entry_id=SECOND_ENTRY_ID, rank=1, score=0.75),
        RankedHit(entry_id=FIRST_ENTRY_ID, rank=2, score=-0.5),
    ]
    sql = str(session.execute.call_args.args[0].compile(dialect=psycopg_dialect()))
    assert "proofvault.entries.course_id" not in sql
    assert "proofvault.entries.kind" not in sql
    assert "proofvault.entries.topic" not in sql


@pytest.mark.parametrize(
    ("vector", "limit", "error"),
    [
        ((1.0,), 5, "finite values"),
        ((float("nan"),) + QUERY_VECTOR[1:], 5, "finite values"),
        ((0.0,) * EMBEDDING_DIMENSIONS, 5, "nonzero"),
        (QUERY_VECTOR, 0, "positive"),
    ],
)
def test_invalid_retrieval_inputs_are_rejected_before_database_access(
    vector: tuple[float, ...], limit: int, error: str
) -> None:
    session = MagicMock(spec=Session)

    with pytest.raises(ValueError, match=error):
        PgvectorSemanticRetriever().retrieve(
            session,
            owner_id=OWNER_ID,
            query_embedding=vector,
            provider="voyage",
            model="voyage-4",
            limit=limit,
        )

    session.execute.assert_not_called()
