import asyncio
import json
import httpx

from typing import Literal
from dataclasses import dataclass, field

from app.services.cache_storage import AsyncCacheStorage
from app.strategies.lru import LRUStrategy
from app.services.reuse_estimator import ReuseEstimator
from app.strategies.reuse_eviction import ReuseAwareLRUStrategy

@dataclass
class PrefetchMeasurement:
    hits_at_start: int
    loaded: int = 0
    used: int = 0
    pending: set[str] = field(default_factory=set)

class HttpCacheController:
    def __init__(
        self,
        redis_client: AsyncCacheStorage,
        origin_client: httpx.AsyncClient,
        capacity_bytes: int,
        origin_url: str,
        *,
        reuse_estimator: ReuseEstimator | None = None,
    ) -> None:
        if capacity_bytes <= 0:
            raise ValueError("Cache capacity must be positive")
        
        self._redis = redis_client
        self._origin = origin_client
        self._origin_url = origin_url
        
        self._capacity_bytes = capacity_bytes
        self._lru: LRUStrategy
        if reuse_estimator is None:
            self._lru = LRUStrategy(capacity=capacity_bytes, size_of=int)
        else:
            self._lru = ReuseAwareLRUStrategy(
                capacity=capacity_bytes,
                estimator=reuse_estimator,
                size_of=int,
            )
        
        self._metadata_lock = asyncio.Lock()
        self._key_locks: dict[str, asyncio.Lock] = {}
        
        self.hits = 0
        self.misses = 0
        self.origin_requests = 0
        self.origin_demand_bytes = 0
        self.origin_prefetch_bytes = 0
        
        self.prefetch_requests = 0
        self.prefetch_hits = 0
        self.prefetch_skipped = 0
        
        self._prefetch_unused: set[str] = set()
        self._prefetch_measurement: PrefetchMeasurement | None = None
    
    async def start_prefetch_measurement(self) -> None:
        async with self._metadata_lock:
            if self._prefetch_measurement is None:
                self._prefetch_measurement = PrefetchMeasurement(self.prefetch_hits)
    
    async def finish_prefetch_measurement(self) -> dict[str, int | float | None] | None:
        async with self._metadata_lock:
            measurement = self._prefetch_measurement
            if measurement is None:
                return None
            self._prefetch_measurement = None
            pending = len(measurement.pending)
            return {
                "loaded": measurement.loaded,
                "used": measurement.used,
                "removed_unused": measurement.loaded - measurement.used - pending,
                "pending_at_end": pending,
                "hits_from_warmup": self.prefetch_hits - measurement.hits_at_start - measurement.used,
                "used_fraction_by_end": measurement.used / measurement.loaded if measurement.loaded else None,
            }
    
    def _discard_unused_prefetch(self, key: str) -> None:
        self._prefetch_unused.discard(key)
        if self._prefetch_measurement is not None:
            self._prefetch_measurement.pending.discard(key) 
    
    async def get_resource(self, resource_id: int) -> dict:
        result, _ = await self.get_resource_with_outcome(resource_id)
        return result

    async def get_resource_with_outcome(self, resource_id: int) -> tuple[dict, Literal["hit", "miss"]]:
        key = f"resource:{resource_id}"
        key_lock = self._key_locks.setdefault(key, asyncio.Lock())
        
        async with key_lock:
            async with self._metadata_lock:
                if self._lru.contains(key):
                    cached = await self._redis.get(key)
                    
                    if cached is not None:
                        self._lru.get(key)
                        self.hits += 1
                        
                        if key in self._prefetch_unused:
                            self.prefetch_hits += 1
                            measurement = self._prefetch_measurement
                            if measurement is not None and key in measurement.pending:
                                measurement.used += 1
                            self._discard_unused_prefetch(key)
                        
                        return json.loads(cached), "hit"
                    
                    self._lru.remove(key)
                    self._discard_unused_prefetch(key)
                
                self.misses += 1
            
            self.origin_requests += 1
            
            response = await self._origin.get(f"{self._origin_url}/resources/{resource_id}")
            response.raise_for_status()
            
            payload = response.content
            self.origin_demand_bytes += len(payload)
            result = response.json()
            
            if len(payload) <= self._capacity_bytes:
                async with self._metadata_lock:
                    await self._store_resource(key, payload, prefetched=False)
            
            return result, "miss"
        
    async def prefetch_resource(self, resource_id: int) -> bool:
        key = f"resource:{resource_id}"
        
        key_lock = self._key_locks.setdefault(key, asyncio.Lock())
        
        async with key_lock:
            async with self._metadata_lock:
                if self._lru.contains(key):
                    cached = await self._redis.get(key)
                    
                    if cached is not None:
                        self.prefetch_skipped += 1
                        return False
                    self._lru.remove(key)
                    self._discard_unused_prefetch(key)
            
            self.origin_requests += 1
            self.prefetch_requests += 1
            
            response = await self._origin.get(f"{self._origin_url}/resources/{resource_id}")
                        
            response.raise_for_status()
            
            payload = response.content
            self.origin_prefetch_bytes += len(payload)
            
            if len(payload) > self._capacity_bytes:
                return False
            
            async with self._metadata_lock:
                await self._store_resource(key, payload, prefetched=True)

            return True
    
    async def _store_resource(self, key: str, payload: bytes, *, prefetched: bool) -> None:
        """Сохраняет ответ и удаляет вытесненные записи под блокировкой метаданных"""
        await self._redis.set(key, payload)
        
        size = str(len(payload))
        if isinstance(self._lru, ReuseAwareLRUStrategy):
            evicted = self._lru.put_with_evictions(key, size, prefetched=prefetched)
        else:
            evicted = self._lru.put_with_evictions(key, size)
        
        for evicted_key in evicted:
            self._discard_unused_prefetch(evicted_key)
        
        if prefetched:
            self._prefetch_unused.add(key)
            measurement = self._prefetch_measurement
            if measurement is not None:
                measurement.loaded += 1
                measurement.pending.add(key)
        
        for evicted_key in evicted:
            await self._redis.delete(evicted_key)       