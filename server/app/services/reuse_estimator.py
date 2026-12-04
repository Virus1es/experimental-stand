from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

@dataclass(frozen=True)
class ReuseObservation:
    prefetched: bool
    reused: bool

class ReuseEstimator:
    def __init__(self) -> None:
        self._probabilities: dict[bool, float] | None = None
    
    def fit(self, observations: Iterable[ReuseObservation]) -> ReuseEstimator:
        total = {False: 0, True: 0}
        reused = {False: 0, True: 0}
        
        for observation in observations:
            group = observation.prefetched
            total[group] += 1
            if observation.reused:
                reused[group] += 1
        
        self._probabilities = {
            group: (reused[group] + 1) / (total[group] + 2)
            for group in total
        }
        
        return self
    
    def predict(self, *, prefetched: bool) -> float:
        if self._probabilities is None:
            raise RuntimeError("ReuseEstimator must be fitted before prediction")
        
        return self._probabilities[prefetched] 