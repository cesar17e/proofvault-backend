"""Validation tests for the search API contracts."""

from uuid import UUID

import pytest
from pydantic import ValidationError

from app.retrieval.contracts import SearchMode
from app.schemas.entry import EntryKind
from app.schemas.search import SearchRanking, SearchRequest


def test_search_defaults_and_math_source_preservation() -> None:
    query = "  Find a result about $\\mathbb{R}^3$.\n"

    request = SearchRequest(query=query)

    assert request.query == query
    assert request.mode is SearchMode.HYBRID
    assert request.limit == 5
    assert request.course_id is request.kind is request.topic is None


@pytest.mark.parametrize("limit", [1, 20])
def test_search_limit_boundaries_and_optional_filters(limit: int) -> None:
    course_id = UUID(int=1)

    request = SearchRequest.model_validate({
        "query": "x" * 5_000,
        "mode": "lexical",
        "limit": limit,
        "course_id": str(course_id),
        "kind": "lemma",
        "topic": "Limits",
    })

    assert request.limit == limit
    assert request.course_id == course_id
    assert request.kind is EntryKind.LEMMA
    assert request.topic == "Limits"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("query", ""),
        ("query", " \t\n"),
        ("query", "x" * 5_001),
        ("query", "Cauchy\x00sequence"),
        ("limit", 0),
        ("limit", 21),
        ("limit", True),
        ("limit", "5"),
        ("mode", "keyword"),
        ("course_id", "not-a-uuid"),
        ("kind", "unknown"),
        ("topic", "x" * 101),
        ("topic", "Analysis\x00"),
    ],
)
def test_search_rejects_invalid_fields(field: str, value: object) -> None:
    payload = {"query": "Cauchy sequences", field: value}

    with pytest.raises(ValidationError) as error:
        SearchRequest.model_validate(payload)

    assert error.value.errors()[0]["loc"] == (field,)


def test_ranking_rejects_nonfinite_scores() -> None:
    with pytest.raises(ValidationError):
        SearchRanking(semantic_similarity=float("nan"))
