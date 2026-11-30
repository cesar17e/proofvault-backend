import logging
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from sqlalchemy.dialects.postgresql.psycopg import dialect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.embeddings import EMBEDDING_DIMENSIONS, EmbeddingBatch, EmbeddingProviderError
from app.retrieval.contracts import (
    LexicalRetriever,
    RankedHit,
    SearchFilters,
    SearchMode,
    SemanticRetriever,
)
from app.schemas.entry import EntryIndexStatus, EntryKind
from app.services.search_service import SearchService, SearchUnavailableError


OWNER_ID, COURSE_ID, SHARED_ID, SEMANTIC_ID, LEXICAL_ID = (
    UUID(int=n) for n in range(1, 6)
)
QUERY = r"Search for $a_n \to L$"
VECTOR = (1.0,) + (0.0,) * (EMBEDDING_DIMENSIONS - 1)
FILTERS = SearchFilters(course_id=COURSE_ID, kind=EntryKind.LEMMA, topic="Limits")


@pytest.fixture
def search_dependencies():
    session = MagicMock(spec=Session)
    provider = MagicMock(name="provider")
    provider.name = "voyage"
    provider.model = "voyage-4"
    semantic = MagicMock(spec=SemanticRetriever)
    lexical = MagicMock(spec=LexicalRetriever)
    semantic.retrieve.return_value = [
        RankedHit(SEMANTIC_ID, 1, 0.9), RankedHit(SHARED_ID, 2, 0.8)
    ]
    lexical.retrieve.return_value = [
        RankedHit(LEXICAL_ID, 1, 0.6), RankedHit(SHARED_ID, 2, 0.4)
    ]

    def embed_before_retrieval(query):
        session.execute.assert_not_called()
        semantic.retrieve.assert_not_called()
        lexical.retrieve.assert_not_called()
        return EmbeddingBatch((VECTOR,), total_tokens=12)

    provider.embed_query.side_effect = embed_before_retrieval
    service = SearchService(
        embedding_provider=provider,
        semantic_retriever=semantic,
        lexical_retriever=lexical,
    )
    return service, session, provider, semantic, lexical


def entry_row(entry_id: UUID, status: str = "ready") -> dict:
    return {
        "id": entry_id,
        "title": "Sequence lemma",
        "kind": "lemma",
        "statement": "A private saved statement",
        "course_id": COURSE_ID,
        "course_name": "Analysis",
        "topic": "Limits",
        "index_status": status,
    }


@pytest.mark.parametrize(
    ("mode", "expected_ids", "candidate_limit"),
    [
        (SearchMode.SEMANTIC, [SEMANTIC_ID, SHARED_ID], 2),
        (SearchMode.LEXICAL, [LEXICAL_ID, SHARED_ID], 2),
        (SearchMode.HYBRID, [SHARED_ID, SEMANTIC_ID], 20),
    ],
)
def test_search_modes_use_the_correct_branches_and_ranked_results(
    search_dependencies, caplog, mode, expected_ids, candidate_limit
) -> None:
    service, session, provider, semantic, lexical = search_dependencies
    session.execute.return_value.mappings.return_value = [
        entry_row(entry_id, "failed" if entry_id == LEXICAL_ID else "ready")
        for entry_id in reversed(expected_ids)
    ]

    with caplog.at_level(logging.INFO, logger="app.services.search_service"):
        results = service.search(
            session, owner_id=OWNER_ID, query=QUERY, mode=mode, filters=FILTERS, limit=2
        )

    assert [result.entry_id for result in results] == expected_ids
    assert [result.rank for result in results] == [1, 2]
    assert results[0].course_name == "Analysis"
    if mode is SearchMode.LEXICAL:
        provider.embed_query.assert_not_called()
        semantic.retrieve.assert_not_called()
        assert results[0].index_status is EntryIndexStatus.FAILED
        assert results[0].semantic is None
    else:
        provider.embed_query.assert_called_once_with(QUERY)
        semantic.retrieve.assert_called_once_with(
            session, owner_id=OWNER_ID, query_embedding=VECTOR, provider="voyage",
            model="voyage-4", filters=FILTERS, limit=candidate_limit,
        )
        assert caplog.records[-1].query_embedding_tokens == 12
    if mode is SearchMode.SEMANTIC:
        lexical.retrieve.assert_not_called()
        assert results[0].lexical is None
    else:
        lexical.retrieve.assert_called_once_with(
            session,
            owner_id=OWNER_ID,
            query=QUERY,
            filters=FILTERS,
            limit=candidate_limit,
        )
    if mode is SearchMode.HYBRID:
        assert results[0].rrf_score == pytest.approx(2 / 62)
        assert results[0].semantic == RankedHit(SHARED_ID, 2, 0.8)
        assert results[0].lexical == RankedHit(SHARED_ID, 2, 0.4)
    else:
        assert results[0].rrf_score is None

    session.execute.assert_called_once()
    statement = session.execute.call_args.args[0]
    compiled = statement.compile(dialect=dialect())
    sql = " ".join(str(compiled).split())
    assert "WHERE proofvault.entries.owner_id = " in sql
    assert "proofvault.courses.owner_id = proofvault.entries.owner_id" in sql
    assert "proofvault.entries.id IN (" in sql
    assert compiled.params == {
        "owner_id_1": OWNER_ID, "id_1": expected_ids, "course_id_1": COURSE_ID,
        "kind_1": "lemma", "topic_1": "Limits",
    }
    assert "proofvault.entries.proof" not in sql
    assert "source_reference" not in sql
    log = caplog.records[-1]
    assert log.search_result_count == 2
    assert log.search_duration_ms >= 0
    assert QUERY not in str(vars(log))
    assert results[0].statement not in str(vars(log))


def test_hybrid_uses_one_branch_when_other_is_empty_and_omits_deleted_entries(
    search_dependencies,
) -> None:
    service, session, _, semantic, lexical = search_dependencies
    semantic.retrieve.return_value = []
    session.execute.return_value.mappings.return_value = [
        entry_row(SHARED_ID, "pending")
    ]

    (result,) = service.search(
        session, owner_id=OWNER_ID, query=QUERY, mode=SearchMode.HYBRID, limit=20
    )

    assert semantic.retrieve.call_args.kwargs["limit"] == 100
    assert lexical.retrieve.call_args.kwargs["limit"] == 100
    assert result.entry_id == SHARED_ID
    assert result.index_status is EntryIndexStatus.PENDING
    assert result.rank == 1
    assert result.semantic is None
    assert result.lexical.rank == 2
    assert result.rrf_score == pytest.approx(1 / 62)


def test_empty_search_skips_entry_loading(search_dependencies) -> None:
    service, session, _, semantic, lexical = search_dependencies
    semantic.retrieve.return_value = []
    lexical.retrieve.return_value = []

    assert service.search(
        session, owner_id=OWNER_ID, query=QUERY, mode=SearchMode.HYBRID, limit=5
    ) == []
    assert lexical.retrieve.call_args.kwargs["limit"] == 25
    session.execute.assert_not_called()


@pytest.mark.parametrize("mode", [SearchMode.SEMANTIC, SearchMode.HYBRID])
def test_voyage_failure_stops_before_database_access(
    search_dependencies, caplog, mode
) -> None:
    service, session, provider, semantic, lexical = search_dependencies
    provider.embed_query.side_effect = EmbeddingProviderError("private provider detail")

    with caplog.at_level(logging.INFO, logger="app.services.search_service"):
        with pytest.raises(
            SearchUnavailableError, match="^Semantic search is temporarily unavailable$"
        ):
            service.search(session, owner_id=OWNER_ID, query=QUERY, mode=mode, limit=5)

    semantic.retrieve.assert_not_called()
    lexical.retrieve.assert_not_called()
    session.execute.assert_not_called()
    assert caplog.records[-1].search_failure_category == "query_embedding"
    assert "private provider detail" not in str(vars(caplog.records[-1]))


def test_zero_query_vector_is_treated_as_provider_failure(search_dependencies) -> None:
    service, session, provider, semantic, lexical = search_dependencies
    provider.embed_query.side_effect = None
    provider.embed_query.return_value = EmbeddingBatch(
        ((0.0,) * EMBEDDING_DIMENSIONS,), total_tokens=2
    )

    with pytest.raises(SearchUnavailableError):
        service.search(
            session, owner_id=OWNER_ID, query=QUERY, mode=SearchMode.HYBRID, limit=5
        )

    semantic.retrieve.assert_not_called()
    lexical.retrieve.assert_not_called()
    session.execute.assert_not_called()


def test_database_failure_is_reported_without_logging_details(
    search_dependencies, caplog
) -> None:
    service, session, provider, _, lexical = search_dependencies
    lexical.retrieve.side_effect = SQLAlchemyError("private database detail")

    with caplog.at_level(logging.INFO, logger="app.services.search_service"):
        with pytest.raises(SQLAlchemyError):
            service.search(
                session, owner_id=OWNER_ID, query=QUERY, mode=SearchMode.LEXICAL,
                limit=5,
            )

    provider.embed_query.assert_not_called()
    session.execute.assert_not_called()
    assert caplog.records[-1].search_failure_category == "database"
    assert "private database detail" not in str(vars(caplog.records[-1]))
