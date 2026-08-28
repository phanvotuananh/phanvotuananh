"""How close are two descriptions?

Used only to split real disagreements from cosmetic ones. Two people writing
"Customer identifier" and "Customer identifier (unique)" have not really
disagreed; "Customer identifier" versus "Order total in VND" is a genuine
conflict and deserves a louder status.

Comparisons only ever run between the distinct descriptions inside a single
column-name group, which is a handful of strings, so a quadratic pure-Python
routine is fine. ``rapidfuzz`` is used when installed, purely for speed.
"""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import List, Sequence, Tuple

from .normalize import split_words

try:  # pragma: no cover - optional accelerator
    from rapidfuzz.distance import Indel

    def _ratio(a: str, b: str) -> float:
        return Indel.normalized_similarity(a, b)

except ImportError:  # pragma: no cover

    def _ratio(a: str, b: str) -> float:
        return SequenceMatcher(None, a, b).ratio()


def _dice(a_tokens: Sequence[str], b_tokens: Sequence[str]) -> float:
    """Token overlap, counting repeats."""
    if not a_tokens or not b_tokens:
        return 0.0
    from collections import Counter

    ca, cb = Counter(a_tokens), Counter(b_tokens)
    overlap = sum((ca & cb).values())
    return 2.0 * overlap / (len(a_tokens) + len(b_tokens))


def _containment(a_tokens: Sequence[str], b_tokens: Sequence[str]) -> float:
    """1.0 when the shorter text's words all appear in the longer one."""
    if not a_tokens or not b_tokens:
        return 0.0
    from collections import Counter

    ca, cb = Counter(a_tokens), Counter(b_tokens)
    overlap = sum((ca & cb).values())
    return overlap / min(len(a_tokens), len(b_tokens))


def similarity(a: str, b: str) -> float:
    """Score in ``[0, 1]``; 1.0 means the two texts are interchangeable."""
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    a_tokens = list(split_words(a))
    b_tokens = list(split_words(b))
    scores = (
        _ratio(a, b),
        _dice(a_tokens, b_tokens),
        # A containing text is only near-identical if it adds little.
        _containment(a_tokens, b_tokens) * _dice(a_tokens, b_tokens) ** 0.5,
    )
    return max(scores)


def pairwise_bounds(texts: Sequence[str]) -> Tuple[float, float]:
    """``(min, max)`` similarity across every pair; ``(1.0, 1.0)`` for one text."""
    if len(texts) < 2:
        return 1.0, 1.0
    lo, hi = 1.0, 0.0
    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            s = similarity(texts[i], texts[j])
            lo = min(lo, s)
            hi = max(hi, s)
    return lo, hi


def cluster(texts: Sequence[str], threshold: float) -> List[List[int]]:
    """Group indices whose texts are transitively similar above ``threshold``."""
    n = len(texts)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(n):
        for j in range(i + 1, n):
            if similarity(texts[i], texts[j]) >= threshold:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[rj] = ri

    buckets: dict = {}
    for i in range(n):
        buckets.setdefault(find(i), []).append(i)
    return list(buckets.values())
