from collections.abc import Iterable
from dataclasses import dataclass

@dataclass(frozen=True)
class EvictionCandidate:
    resource_id: str
    reuse_probability: float
    last_access_index: int

def select_eviction_candidate(
    candidates: Iterable[EvictionCandidate]
) -> EvictionCandidate | None:
    """Выбирает объект с наименьшей вероятностью повтороного обращения"""
    
    return min(
        candidates,
        key=lambda candidate: (
            candidate.reuse_probability,
            candidate.last_access_index,
        ),
        default=None,
    )