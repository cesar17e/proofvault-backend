"""Request and response contracts for mathematical library search."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, PositiveInt, field_validator

from app.retrieval.contracts import SearchMode
from app.schemas.entry import EntryIndexStatus, EntryKind, EntryTopic
from app.services.search_service import MAX_SEARCH_LIMIT


SearchSource = Literal["semantic", "lexical"]


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=5_000)
    mode: SearchMode = SearchMode.HYBRID
    limit: int = Field(default=5, ge=1, le=MAX_SEARCH_LIMIT, strict=True)
    course_id: UUID | None = None
    kind: EntryKind | None = None
    topic: EntryTopic | None = None

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, query: str) -> str:
        if not query.strip():
            raise ValueError("search query must not be blank")
        return query

    @field_validator("query", "topic")
    @classmethod
    def text_must_not_contain_nul(cls, value: str | None) -> str | None:
        if value is not None and "\x00" in value:
            raise ValueError("search text must not contain NUL characters")
        return value


class SearchRanking(BaseModel):
    model_config = ConfigDict(frozen=True)

    semantic_rank: PositiveInt | None = None
    semantic_similarity: FiniteFloat | None = Field(None, description="Cosine similarity")
    lexical_rank: PositiveInt | None = None
    lexical_score: FiniteFloat | None = Field(None, description="Text retrieval score")
    rrf_score: FiniteFloat | None = Field(None, description="Reciprocal Rank Fusion score")


class SearchResultResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    rank: PositiveInt
    entry_id: UUID
    title: str
    kind: EntryKind
    statement: str
    course_id: UUID | None
    course_name: str | None
    topic: str | None
    index_status: EntryIndexStatus
    matched_by: list[SearchSource]
    ranking: SearchRanking


class SearchResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    mode: SearchMode
    result_count: int = Field(ge=0)
    results: list[SearchResultResponse]
