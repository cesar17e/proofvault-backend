from uuid import UUID

import pytest

from app.retrieval.contracts import RankedHit
from app.retrieval.rrf import fuse_rankings


def test_fusion_uses_ranks_and_keeps_only_best_appearance_per_source() -> None:
    overlap, semantic_only, lexical_only = (UUID(int=n) for n in (1, 2, 3))
    best_semantic = RankedHit(overlap, rank=3, score=-0.2)
    best_lexical = RankedHit(overlap, rank=2, score=0.01)

    matches = fuse_rankings(
        [
            RankedHit(overlap, rank=9, score=0.9),
            RankedHit(semantic_only, rank=1, score=1.0),
            best_semantic,
        ],
        [best_lexical, RankedHit(lexical_only, rank=1, score=500.0)],
    )

    assert [match.entry_id for match in matches] == [
        overlap, semantic_only, lexical_only
    ]
    assert matches[0].rrf_score == pytest.approx(1 / 63 + 1 / 62)
    assert matches[0].semantic == best_semantic
    assert matches[0].lexical == best_lexical
    assert matches[1].rrf_score == pytest.approx(1 / 61)
    assert matches[1].lexical is None
    assert matches[2].semantic is None


def test_empty_rankings_and_one_empty_branch() -> None:
    hit = RankedHit(UUID(int=1), rank=1, score=0.8)

    assert fuse_rankings([], []) == []
    (match,) = fuse_rankings([hit], [])
    assert match.semantic == hit
    assert match.lexical is None
    assert match.rrf_score == pytest.approx(1 / 61)
