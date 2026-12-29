"""Lightweight stage timing used for the performance metrics."""

from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass, field


@dataclass
class Timings:
    """Collects wall-clock milliseconds per named stage."""

    stages: dict[str, float] = field(default_factory=dict)
    # Point-in-time measurements that are *not* additive stages, e.g.
    # time-to-first-token (already contained in "generation").
    marks: dict[str, float] = field(default_factory=dict)

    def mark(self, name: str, ms: float) -> None:
        self.marks[name] = ms

    @contextmanager
    def track(self, stage: str):
        start = time.perf_counter()
        try:
            yield
        finally:
            self.stages[stage] = self.stages.get(stage, 0.0) + (time.perf_counter() - start) * 1000

    @property
    def total_ms(self) -> float:
        return sum(self.stages.values())

    def as_dict(self) -> dict[str, float]:
        return {
            **{k: round(v, 1) for k, v in self.stages.items()},
            "total": round(self.total_ms, 1),
            **{k: round(v, 1) for k, v in self.marks.items()},
        }
