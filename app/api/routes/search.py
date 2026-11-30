"""Authenticated search over the current user's mathematical library."""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy.exc import SQLAlchemyError

from app.api.dependencies import (
    CurrentUserDependency,
    DbSessionDependency,
    SearchServiceDependency,
)
from app.retrieval.contracts import SearchFilters
from app.schemas.search import (
    SearchRanking,
    SearchRequest,
    SearchResponse,
    SearchResultResponse,
    SearchSource,
)
from app.services.search_service import SearchResult, SearchUnavailableError


router = APIRouter(prefix="/search", tags=["search"])


@router.post(
    "",
    response_model=SearchResponse,
    summary="Search your mathematical library",
    responses={
        401: {"description": "Missing or invalid access token"},
        500: {"description": "Search could not be completed"},
        503: {"description": "Authentication or semantic search temporarily unavailable"},
    },
)
def search_entries(
    payload: SearchRequest,
    current_user: CurrentUserDependency,
    session: DbSessionDependency,
    search_service: SearchServiceDependency,
) -> SearchResponse:
    """Search saved entries by meaning, text, or both. Open an entry for its proof."""
    try:
        results = search_service.search(
            session,
            owner_id=current_user.id,
            query=payload.query,
            mode=payload.mode,
            limit=payload.limit,
            filters=SearchFilters(
                course_id=payload.course_id, kind=payload.kind, topic=payload.topic
            ),
        )
    except SearchUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Semantic search is temporarily unavailable",
        ) from None
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Search could not be completed",
        ) from None

    return SearchResponse(
        mode=payload.mode,
        result_count=len(results),
        results=[_result_response(result) for result in results],
    )


def _result_response(result: SearchResult) -> SearchResultResponse:
    semantic, lexical = result.semantic, result.lexical
    matched_by: list[SearchSource] = []
    if semantic is not None:
        matched_by.append("semantic")
    if lexical is not None:
        matched_by.append("lexical")

    return SearchResultResponse(
        rank=result.rank,
        entry_id=result.entry_id,
        title=result.title,
        kind=result.kind,
        statement=result.statement,
        course_id=result.course_id,
        course_name=result.course_name,
        topic=result.topic,
        index_status=result.index_status,
        matched_by=matched_by,
        ranking=SearchRanking(
            semantic_rank=semantic.rank if semantic is not None else None,
            semantic_similarity=semantic.score if semantic is not None else None,
            lexical_rank=lexical.rank if lexical is not None else None,
            lexical_score=lexical.score if lexical is not None else None,
            rrf_score=result.rrf_score,
        ),
    )
