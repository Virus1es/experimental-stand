from collections.abc import Callable, Iterator
from prometheus_client import Histogram
from prometheus_client.core import CounterMetricFamily
from prometheus_fastapi_instrumentator.metrics import Info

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

def resource_request_duration() -> Callable[[Info], None]:
    duration = Histogram(
        "cachelab_resource_request_duration_seconds",
        "Duration of resource HTTP requests by cache policy",
        labelnames=("policy",),
        buckets=(
            0.001, 0.0025, 0.005, 0.01, 0.025, 0.05,
            0.06, 0.065, 0.07, 0.08, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0,
        ),
    )
    
    def observe(info: Info) -> None:
        if info.method == "GET" and info.modified_handler == "/api/resources/{resource_id}":
            policy = info.request.app.state.cache_policy
            duration.labels(policy=policy).observe(info.modified_duration)
    
    return observe
        