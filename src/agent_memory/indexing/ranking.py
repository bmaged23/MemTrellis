"""Model-free BM25 keyword scoring and reciprocal rank fusion."""

import math
from collections import Counter
from functools import lru_cache
from typing import Dict, Hashable, List, TypeVar

from agent_memory.core.text import tokenize

Key = TypeVar("Key", bound=Hashable)


@lru_cache(maxsize=50_000)
def _term_counts(text: str) -> Counter:
    return Counter(tokenize(text))


def bm25_scores(query: str, docs: Dict[Key, str], k1: float = 1.5, b: float = 0.75) -> Dict[Key, float]:
    """
    BM25 of every document against the query, scaled to 0..1 (share of the best score the query's terms
    could reach), so thresholds mean the same for any query length. Statistics come only from `docs`.
    """
    counts = {key: _term_counts(text) for key, text in docs.items()}
    if not counts:
        return {}
    lengths = {key: sum(c.values()) for key, c in counts.items()}
    average = sum(lengths.values()) / len(lengths) or 1.0
    terms = set(_term_counts(query))
    idf = {}
    for term in terms:
        containing = sum(term in c for c in counts.values())
        idf[term] = math.log(1 + (len(counts) - containing + 0.5) / (containing + 0.5))
    ceiling = sum(idf.values()) * (k1 + 1)
    scores = {}
    for key, c in counts.items():
        norm = k1 * (1 - b + b * lengths[key] / average)
        total = sum(idf[t] * c[t] * (k1 + 1) / (c[t] + norm) for t in terms if t in c)
        scores[key] = total / ceiling if ceiling else 0.0
    return scores


def reciprocal_rank_fusion(*score_maps: Dict[Key, float], k: int = 60) -> Dict[Key, float]:
    """Combines rankings: each contributes 1 / (k + rank). Equal scores share a rank."""
    fused: Dict[Key, float] = {}
    for scores in score_maps:
        ordered: List = sorted(scores.items(), key=lambda x: x[1], reverse=True)
        rank, previous = 0, None
        for position, (key, score) in enumerate(ordered, 1):
            if score != previous:
                rank, previous = position, score
            fused[key] = fused.get(key, 0.0) + 1.0 / (k + rank)
    return fused
