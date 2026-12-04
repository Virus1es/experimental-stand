from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.models.access import ResourseAccess
from app.services.reuse_estimator import ReuseObservation

@dataclass(frozen=True)
class CacheInsertion:
    resource_id: str
    after_request_index: int
    prefetched: bool

def build_reuse_observations(
    trace: Sequence[ResourseAccess],
    insertions: Iterable[CacheInsertion],
    *,
    horizon: int,
) -> list[ReuseObservation]:
    if horizon <= 0:
        raise ValueError("horizon must be positive")
    
    observations: list[ReuseObservation] = []
    
    for insertion in insertions:
        index = insertion.after_request_index
        if not 0 <= index < len(trace):
            raise ValueError(f"Insertion index is outside the trace: {index}")
        
        window_start = index + 1
        window_end = window_start + horizon
        
        if window_end > len(trace):
            continue
        
        reused = any(
            access.resource_id == insertion.resource_id
            for access in trace[window_start:window_end]
        )
        
        observations.append(
            ReuseObservation(prefetched=insertion.prefetched, reused=reused)
        )
    
    return observations