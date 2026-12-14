from app.strategies.base import CacheStrategy
from app.strategies.factory import create_strategy
from app.services.reuse_estimator import ReuseEstimator
from app.strategies.reuse_eviction import ReuseAwareLRUStrategy

class CacheService:

    def __init__(
        self, 
        strategy: str, 
        capacity: int,
        *,
        reuse_estimator: ReuseEstimator | None = None,
    ) -> None:
        self._strategy: CacheStrategy
        
        if strategy.lower() == "reuse-aware-lru":
            if reuse_estimator is None:
                raise ValueError("reuse-aware-lru requires a fiited reuse estimator")
            
            self._strategy = ReuseAwareLRUStrategy(
                capacity=capacity,
                estimator=reuse_estimator,
            )
        else:
            self._strategy = create_strategy(name=strategy, capacity=capacity)
    
    def get(self, key: str) -> str | None:
        return self._strategy.get(key)
    
    def put(self, key: str, value: str) -> str | None:
        self._strategy.put(key, value)
    
    def put_prefetched(self, key: str, value: str) -> None:
        if isinstance(self._strategy, ReuseAwareLRUStrategy):
            self._strategy.put_with_evictions(key, value, prefetched=True)
        else:
            self.put(key, value)
    
    def remove(self, key: str) -> None:
        self._strategy.remove(key)
    
    def clear(self) -> None:
        self._strategy.clear()
    
    def get_metrics(self):
        return self._strategy.get_metrics()
    
    def size(self) -> int:
        return len(self._strategy)
    
    def contains(self, key: str) -> bool:
        return self._strategy.contains(key)