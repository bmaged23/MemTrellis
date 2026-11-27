"""Latency percentile recording and hardware description for published performance limits."""

import math
import os
import platform
import sys
import time
from contextlib import contextmanager
from typing import Dict, Iterator, List


class LatencyRecorder:
    """Collects per-operation latencies (milliseconds) and reports nearest-rank percentiles."""

    def __init__(self) -> None:
        self._samples: List[float] = []

    @contextmanager
    def time(self) -> Iterator[None]:
        start = time.perf_counter()
        try:
            yield
        finally:
            self._samples.append((time.perf_counter() - start) * 1000.0)

    def record_ms(self, value: float) -> None:
        self._samples.append(value)

    def __len__(self) -> int:
        return len(self._samples)

    def percentile(self, p: float) -> float:
        """Nearest-rank percentile; 0.0 when no samples exist."""
        if not self._samples:
            return 0.0
        ordered = sorted(self._samples)
        rank = max(1, math.ceil(p / 100.0 * len(ordered)))
        return ordered[min(rank, len(ordered)) - 1]

    def summary(self) -> Dict[str, float]:
        return {
            "count": float(len(self._samples)),
            "p50_ms": round(self.percentile(50), 4),
            "p95_ms": round(self.percentile(95), 4),
            "p99_ms": round(self.percentile(99), 4),
            "max_ms": round(max(self._samples), 4) if self._samples else 0.0,
        }


def hardware_info() -> Dict[str, object]:
    """Describes the machine a measurement ran on (so published numbers are attributable)."""
    mem_kb = None
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    mem_kb = int(line.split()[1])
                    break
    except OSError:
        pass
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
        "mem_total_mb": round(mem_kb / 1024) if mem_kb else None,
    }
