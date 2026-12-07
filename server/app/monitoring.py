from collections.abc import Iterator
from prometheus_client.core import CounterMetricFamily

from app.services.http_cache_controller import HttpCacheController

class CacheMetricsCollector:
    def __init__(self, controller: HttpCacheController, policy: str) -> None:
        self._controller = controller
        self._policy = policy
    
    def collect(self) -> Iterator[CounterMetricFamily]:
        controller = self._controller
        policy = self._policy
        
        accesses = CounterMetricFamily(
            "cachelab_cache_accesses",
            "Cache lookups by outcome",
            labels=["policy", "outcome"]
        )
        accesses.add_metric([policy, "hit"], controller.hits)
        accesses.add_metric([policy, "miss"], controller.misses)
        yield accesses
        
        origin_requests = CounterMetricFamily(
            "cachelab_origin_requests",
            "HTTP requests sent to origin",
            labels=["policy"]
        )
        origin_requests.add_metric([policy], controller.origin_requests)
        yield origin_requests
        
        origin_bytes = CounterMetricFamily(
            "cachelab_origin_bytes",
            "Response bytes loaded from origin",
            labels=["policy", "source"],
        )
        origin_bytes.add_metric([policy, "demand"], controller.origin_demand_bytes)
        origin_bytes.add_metric([policy, "prefetch"], controller.origin_prefetch_bytes)
        yield origin_bytes