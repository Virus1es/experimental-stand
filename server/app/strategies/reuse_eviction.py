from collections.abc import Callable, Iterable
from dataclasses import dataclass

from app.services.reuse_estimator import ReuseEstimator
from app.strategies.lru import LRUStrategy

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

class ReuseAwareLRUStrategy(LRUStrategy):
    def __init__(
        self, 
        capacity: int, 
        *, 
        estimator: ReuseEstimator,
        size_of: Callable[[str], int] | None = None
    ) -> None:
        super().__init__(capacity, size_of=size_of)
        self._estimator = estimator
        self._prefetched_keys: set[str] = set()
    
    def put_with_evictions(
        self, 
        key: str, 
        value: str,
        *,
        prefetched: bool = False,
    ) -> list[str]:
        evicted = super().put_with_evictions(key, value)
        self._prefetched_keys.difference_update(evicted)
        
        if prefetched and self.contains(key):
            self._prefetched_keys.add(key)
        else:
            self._prefetched_keys.discard(key)
        
        return evicted
    
    def _select_eviction_key(self, incoming_key: str) -> str:
        victim = select_eviction_candidate(
            EvictionCandidate(
                resource_id=key,
                reuse_probability=self._estimator.predict(
                    prefetched=key in self._prefetched_keys
                ),
                last_access_index=recency_rank,
            )
            for recency_rank, key in enumerate(self._cache)
            if key != incoming_key
        )
        if victim is None:
            raise RuntimeError("Cache capacity exceeded without an eviction candidate")
        
        return victim.resource_id
    
    def remove(self, key: str) -> None:
        super().remove(key)
        self._prefetched_keys.discard(key)
    
    def clear(self) -> None:
        super().clear()
        self._prefetched_keys.clear()