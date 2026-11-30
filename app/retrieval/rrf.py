"""Reciprocal Rank Fusion for semantic and lexical rankings."""

from collections.abc import Iterable
from uuid import UUID

from app.retrieval.contracts import RankedHit, SearchMatch


RRF_RANK_CONSTANT = 60

#This function fuses the rankings from semantic and lexical retrieval methods using Reciprocal Rank Fusion (RRF). It takes two iterables of RankedHit objects (one for semantic hits and one for lexical hits) and combines them into a single list of SearchMatch objects, ensuring that each entry is counted at most once. The RRF score is calculated based on the ranks of the hits, and the final list is sorted by score, rank, and entry ID.

def fuse_rankings(
    semantic_hits: Iterable[RankedHit], lexical_hits: Iterable[RankedHit]
) -> list[SearchMatch]:
    """Combine one-based ranks, counting each entry at most once per retriever."""
    semantic = _best_hits(semantic_hits)
    lexical = _best_hits(lexical_hits)
    ranked_matches: list[tuple[float, int, SearchMatch]] = []

    for entry_id in semantic.keys() | lexical.keys():
        semantic_hit = semantic.get(entry_id)
        lexical_hit = lexical.get(entry_id)
        ranks = [hit.rank for hit in (semantic_hit, lexical_hit) if hit is not None]
        score = sum(1.0 / (RRF_RANK_CONSTANT + rank) for rank in ranks)
        match = SearchMatch(
            entry_id=entry_id,
            semantic=semantic_hit,
            lexical=lexical_hit,
            rrf_score=score,
        )
        ranked_matches.append((-score, min(ranks), match))

    ranked_matches.sort(key=lambda item: (item[0], item[1], item[2].entry_id))
    return [match for _, _, match in ranked_matches]


#This function is used to ensure that if an entry appears in both semantic and lexical hits, we only keep the best rank for that entry. It returns a dictionary mapping entry IDs to their best RankedHit.

def _best_hits(hits: Iterable[RankedHit]) -> dict[UUID, RankedHit]:
    best: dict[UUID, RankedHit] = {}
    for hit in hits:
        previous = best.get(hit.entry_id)
        if previous is None or hit.rank < previous.rank:
            best[hit.entry_id] = hit
    return best
