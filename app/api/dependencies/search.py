"""Wire the internal search service to its production retrievers."""

from typing import Annotated

from fastapi import Depends

from app.api.dependencies.embedding import EmbeddingProviderDependency
from app.retrieval.postgres_fts import PostgresFullTextRetriever
from app.retrieval.semantic import PgvectorSemanticRetriever
from app.services.search_service import SearchService


def get_search_service(embedding_provider: EmbeddingProviderDependency) -> SearchService:
    return SearchService(
        embedding_provider=embedding_provider,
        semantic_retriever=PgvectorSemanticRetriever(),
        lexical_retriever=PostgresFullTextRetriever(),
    )


SearchServiceDependency = Annotated[SearchService, Depends(get_search_service)]
