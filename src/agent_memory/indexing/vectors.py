"""
Cosine similarity over many vectors. Uses numpy when it is installed (optional extra ``fast``); otherwise
pure Python. Vectors are normalized once, when stored, so a comparison is a single dot product.
"""

import array
import math
from operator import mul
from typing import Any, List, Sequence

try:
    import numpy as np
except ImportError:  # pragma: no cover - exercised by forcing np to None in tests
    np = None  # type: ignore[assignment]


def prepare(vector: Sequence[float]) -> Any:
    """A unit-length, compact copy of the vector in the active backend's format."""
    if np is not None:
        prepared = np.asarray(vector, dtype=np.float64)
        norm = float(np.linalg.norm(prepared))
        return prepared / norm if norm else prepared
    norm = math.sqrt(sum(x * x for x in vector))
    return array.array("d", (x / norm for x in vector) if norm else vector)


def similarities(query: Any, vectors: List[Any]) -> List[float]:
    """Cosine similarity of a prepared query with each prepared vector; 0.0 where dimensions differ."""
    if not vectors:
        return []
    size = len(query)
    if not size:
        return [0.0] * len(vectors)
    if np is not None:
        usable = [i for i, v in enumerate(vectors) if len(v) == size]
        out = [0.0] * len(vectors)
        if usable:
            scores = np.stack([vectors[i] for i in usable]) @ query
            for i, score in zip(usable, scores.tolist()):
                out[i] = score
        return out
    sumprod = getattr(math, "sumprod", None)  # Python 3.12+
    if sumprod is not None:
        return [sumprod(query, v) if len(v) == size else 0.0 for v in vectors]
    return [sum(map(mul, query, v)) if len(v) == size else 0.0 for v in vectors]
