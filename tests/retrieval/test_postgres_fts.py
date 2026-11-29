from unittest.mock import MagicMock
from uuid import UUID

import pytest
from sqlalchemy.dialects.postgresql.psycopg import dialect as psycopg_dialect
from sqlalchemy.orm import Session

from app.retrieval.contracts import RankedHit, SearchFilters
from app.retrieval.postgres_fts import PostgresFullTextRetriever
from app.schemas.entry import EntryKind


OWNER_ID = UUID(int=1)
COURSE_ID = UUID(int=2)
FIRST_ENTRY_ID = UUID(int=3)
SECOND_ENTRY_ID = UUID(int=4)


def test_lexical_sql_matches_owned_entries_regardless_of_embedding_status() -> None:
    session = MagicMock(spec=Session)
    session.execute.return_value = []
    query = r'"uniform convergence" OR $\varepsilon_n \to 0$'

    hits = PostgresFullTextRetriever().retrieve(
        session,
        owner_id=OWNER_ID,
        query=query,
        filters=SearchFilters(course_id=COURSE_ID, kind=EntryKind.LEMMA, topic="Limits"),
        limit=5,
    )

    session.execute.assert_called_once()
    statement = session.execute.call_args.args[0]
    compiled = statement.compile(dialect=psycopg_dialect())
    sql = " ".join(str(compiled).split())
    assert hits == []
    assert tuple(statement.selected_columns.keys()) == ("id", "lexical_score")
    assert "ts_rank_cd(proofvault.entries.search_vector, websearch_to_tsquery(" in sql
    assert "proofvault.entries.search_vector @@ websearch_to_tsquery(" in sql
    assert "WHERE proofvault.entries.owner_id = " in sql
    assert "AND proofvault.entries.course_id = " in sql
    assert "AND proofvault.entries.kind = " in sql
    assert "AND proofvault.entries.topic = " in sql
    assert "ORDER BY lexical_score DESC, proofvault.entries.id ASC LIMIT " in sql
    assert "index_status" not in sql
    assert "entry_embeddings" not in sql
    assert query not in sql
    assert set(compiled.params.values()) == {
        "pg_catalog.english", query, OWNER_ID, COURSE_ID, "lemma", "Limits", 5
    }


def test_lexical_hits_preserve_database_rank_and_score() -> None:
    session = MagicMock(spec=Session)
    session.execute.return_value = [(SECOND_ENTRY_ID, 0.9), (FIRST_ENTRY_ID, 0.4)]

    hits = PostgresFullTextRetriever().retrieve(
        session, owner_id=OWNER_ID, query="sequences", limit=2
    )

    assert hits == [
        RankedHit(entry_id=SECOND_ENTRY_ID, rank=1, score=0.9),
        RankedHit(entry_id=FIRST_ENTRY_ID, rank=2, score=0.4),
    ]
    sql = str(session.execute.call_args.args[0])
    assert "course_id" not in sql
    assert "entries.kind" not in sql
    assert "entries.topic" not in sql


def test_invalid_limit_is_rejected_before_database_access() -> None:
    session = MagicMock(spec=Session)

    with pytest.raises(ValueError, match="positive"):
        PostgresFullTextRetriever().retrieve(
            session, owner_id=OWNER_ID, query="sequences", limit=0
        )

    session.execute.assert_not_called()
