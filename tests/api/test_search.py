from unittest.mock import MagicMock
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import (
    get_db,
    get_embedding_provider,
    get_jwt_verifier,
    get_search_service,
)
from app.api.router import api_router
from app.auth import InvalidAccessTokenError, JWKSUnavailableError, SupabaseJWTClaims
from app.embeddings import (
    EMBEDDING_DIMENSIONS,
    EmbeddingBatch,
    EmbeddingProvider,
    EmbeddingProviderError,
)
from app.retrieval.contracts import RankedHit, SearchFilters, SearchMode
from app.schemas.entry import EntryIndexStatus, EntryKind
from app.services.search_service import SearchResult, SearchService


SEARCH_PATH = "/api/v1/search"
OWNER_ID, COURSE_ID, ENTRY_ID, SESSION_ID = (UUID(int=n) for n in range(1, 5))
HEADERS = {"Authorization": "Bearer synthetic-token"}
QUERY = "  Find a theorem about $a_n \\to L$.\n"
STATEMENT = "Every convergent sequence is bounded."


@pytest.fixture
def search_api():
    application = FastAPI()
    application.include_router(api_router)
    session = MagicMock(spec=Session)
    provider = MagicMock(spec=EmbeddingProvider)
    verifier = MagicMock()
    verifier.verify.return_value = SupabaseJWTClaims(
        iss="https://project-ref.supabase.co/auth/v1",
        aud="authenticated",
        exp=2_000_000_000,
        iat=1_900_000_000,
        sub=OWNER_ID,
        role="authenticated",
        aal="aal1",
        session_id=SESSION_ID,
        email="student@example.com",
        phone="",
        is_anonymous=False,
    )
    application.dependency_overrides[get_db] = lambda: session
    application.dependency_overrides[get_embedding_provider] = lambda: provider
    application.dependency_overrides[get_jwt_verifier] = lambda: verifier

    with TestClient(application) as client:
        yield application, client, session, provider, verifier


def test_default_hybrid_search_returns_rank_metadata_for_authenticated_owner(
    search_api,
) -> None:
    application, client, session, _, verifier = search_api
    service = MagicMock(spec=SearchService)
    service.search.return_value = [
        SearchResult(
            rank=1,
            entry_id=ENTRY_ID,
            title="Convergent sequences",
            kind=EntryKind.LEMMA,
            statement=STATEMENT,
            course_id=COURSE_ID,
            course_name="Analysis",
            topic="Limits",
            index_status=EntryIndexStatus.READY,
            semantic=RankedHit(ENTRY_ID, rank=2, score=0.87),
            lexical=RankedHit(ENTRY_ID, rank=1, score=0.4),
            rrf_score=1 / 62 + 1 / 61,
        )
    ]
    application.dependency_overrides[get_search_service] = lambda: service

    response = client.post(SEARCH_PATH, headers=HEADERS, json={
        "query": QUERY,
        "course_id": str(COURSE_ID),
        "kind": "lemma",
        "topic": "Limits",
    })

    assert response.status_code == 200
    verifier.verify.assert_called_once_with("synthetic-token")
    service.search.assert_called_once_with(
        session,
        owner_id=OWNER_ID,
        query=QUERY,
        mode=SearchMode.HYBRID,
        limit=5,
        filters=SearchFilters(course_id=COURSE_ID, kind=EntryKind.LEMMA, topic="Limits"),
    )
    assert response.json() == {
        "mode": "hybrid",
        "result_count": 1,
        "results": [{
            "rank": 1,
            "entry_id": str(ENTRY_ID),
            "title": "Convergent sequences",
            "kind": "lemma",
            "statement": STATEMENT,
            "course_id": str(COURSE_ID),
            "course_name": "Analysis",
            "topic": "Limits",
            "index_status": "ready",
            "matched_by": ["semantic", "lexical"],
            "ranking": {
                "semantic_rank": 2,
                "semantic_similarity": 0.87,
                "lexical_rank": 1,
                "lexical_score": 0.4,
                "rrf_score": 1 / 62 + 1 / 61,
            },
        }],
    }


@pytest.mark.parametrize(
    ("headers", "failure", "status_code"),
    [
        ({}, None, 401),
        (HEADERS, InvalidAccessTokenError("private verifier detail"), 401),
        (HEADERS, JWKSUnavailableError("private verifier detail"), 503),
    ],
)
def test_search_requires_authentication_before_retrieval(
    search_api, headers, failure, status_code
) -> None:
    _, client, session, provider, verifier = search_api
    verifier.verify.side_effect = failure

    response = client.post(SEARCH_PATH, headers=headers, json={"query": QUERY})

    assert response.status_code == status_code
    if status_code == 401:
        assert response.headers["www-authenticate"] == "Bearer"
    assert "private verifier detail" not in response.text
    session.execute.assert_not_called()
    provider.embed_query.assert_not_called()


@pytest.mark.parametrize("body", [{}, {"query": QUERY, "owner_id": str(UUID(int=9))}])
def test_search_rejects_missing_query_and_client_supplied_owner(search_api, body) -> None:
    _, client, session, provider, _ = search_api

    response = client.post(SEARCH_PATH, headers=HEADERS, json=body)

    assert response.status_code == 422
    session.execute.assert_not_called()
    provider.embed_query.assert_not_called()


@pytest.mark.parametrize("mode", ["semantic", "lexical"])
def test_single_mode_search_returns_its_own_scores(search_api, mode: str) -> None:
    _, client, session, provider, _ = search_api
    lexical = mode == "lexical"
    if lexical:
        provider.embed_query.side_effect = EmbeddingProviderError("private provider detail")
    else:
        vector = (1.0,) + (0.0,) * (EMBEDDING_DIMENSIONS - 1)
        provider.embed_query.return_value = EmbeddingBatch((vector,), total_tokens=8)
        provider.name = "voyage"
        provider.model = "voyage-4"
    loaded_entries = MagicMock()
    loaded_entries.mappings.return_value = [{
        "id": ENTRY_ID,
        "title": "Convergent sequences",
        "kind": "lemma",
        "statement": STATEMENT,
        "course_id": None,
        "course_name": None,
        "topic": None,
        "index_status": "failed" if lexical else "ready",
    }]
    session.execute.side_effect = [[(ENTRY_ID, 0.25)], loaded_entries]

    response = client.post(
        SEARCH_PATH, headers=HEADERS, json={"query": QUERY, "mode": mode, "limit": 1}
    )

    assert response.status_code == 200
    assert response.json()["mode"] == mode
    assert response.json()["result_count"] == 1
    result = response.json()["results"][0]
    assert result["index_status"] == ("failed" if lexical else "ready")
    assert result["matched_by"] == [mode]
    assert result["ranking"] == {
        "semantic_rank": None if lexical else 1,
        "semantic_similarity": None if lexical else 0.75,
        "lexical_rank": 1 if lexical else None,
        "lexical_score": 0.25 if lexical else None,
        "rrf_score": None,
    }
    assert not {"proof", "owner_id", "source_reference"}.intersection(result)
    if lexical:
        provider.embed_query.assert_not_called()
    else:
        provider.embed_query.assert_called_once_with(QUERY)


def test_course_filter_stays_owner_scoped_and_empty_results_return_200(search_api) -> None:
    _, client, session, _, _ = search_api
    foreign_course = UUID(int=999)
    session.execute.return_value = []

    response = client.post(SEARCH_PATH, headers=HEADERS, json={
        "query": QUERY, "mode": "lexical", "course_id": str(foreign_course),
    })

    assert response.status_code == 200
    assert response.json() == {"mode": "lexical", "result_count": 0, "results": []}
    session.execute.assert_called_once()
    compiled = session.execute.call_args.args[0].compile()
    assert "WHERE proofvault.entries.owner_id = " in str(compiled)
    assert "AND proofvault.entries.course_id = " in str(compiled)
    assert compiled.params["owner_id_1"] == OWNER_ID
    assert compiled.params["course_id_1"] == foreign_course


@pytest.mark.parametrize("mode", ["semantic", "hybrid"])
def test_search_maps_embedding_failures_to_safe_503(search_api, mode: str) -> None:
    _, client, session, provider, _ = search_api
    provider.embed_query.side_effect = EmbeddingProviderError("private provider detail")

    response = client.post(
        SEARCH_PATH, headers=HEADERS, json={"query": QUERY, "mode": mode}
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "Semantic search is temporarily unavailable"}
    provider.embed_query.assert_called_once_with(QUERY)
    session.execute.assert_not_called()


def test_search_maps_database_failure_to_safe_500(search_api) -> None:
    _, client, session, _, _ = search_api
    session.execute.side_effect = SQLAlchemyError("private connection details")

    response = client.post(
        SEARCH_PATH, headers=HEADERS, json={"query": QUERY, "mode": "lexical"}
    )

    assert response.status_code == 500
    assert response.json() == {"detail": "Search could not be completed"}


def test_openapi_documents_search_contract_and_authentication(search_api) -> None:
    _, client, _, _, _ = search_api
    schema = client.get("/openapi.json").json()
    operation = schema["paths"][SEARCH_PATH]["post"]
    schemas = schema["components"]["schemas"]

    assert operation["security"] == [{"SupabaseAccessToken": []}]
    assert {"200", "401", "422", "500", "503"} <= operation["responses"].keys()
    assert schemas["SearchMode"]["enum"] == ["semantic", "lexical", "hybrid"]
    assert schemas["SearchRequest"]["properties"]["mode"]["default"] == "hybrid"
