import httpx
import os
import json

from contextlib import asynccontextmanager
from redis.asyncio import Redis
from fastapi import FastAPI
from pathlib import Path
from prometheus_fastapi_instrumentator import Instrumentator, metrics
from prometheus_client import REGISTRY

from app.monitoring import CacheMetricsCollector, resource_request_duration
from app.api.routes.health import router as health_router
from app.api.routes.resources import router as resources_router
from app.api.routes.experiment import router as experiment_router
from app.services.http_cache_controller import HttpCacheController
from app.services.redis_cache_storage import RedisCacheStorage
from app.services.http_prefetch_coordinator import HttpPrefetchCoordinator
from app.services.http_prefetch_executor import HttpPrefetchExecutor
from app.services.resource_path_mapper import PathMappedPredictor, ResourcePathMapper
from app.services.frequency_predictor import FrequencyPredictor
from app.services.reuse_estimator import ReuseEstimator, ReuseObservation
from app.services.trace_service import TraceService
from app.monitoring import CacheMetricsCollector

def load_reuse_estimator(path: Path, expected: dict) -> ReuseEstimator:
    artifact = json.loads(path.read_text(encoding="utf-8"))
    
    for name,expected_value in expected.items():
        actual_value = artifact.get(name)
        if actual_value != expected_value:
            raise ValueError(
                f"Reuse calibration mismatch for {name}: "
                f"expected {expected_value!r}, got {actual_value!r}"
            )
    
    return ReuseEstimator().fit(
        ReuseObservation(**item) for item in artifact["observations"]
    )

@asynccontextmanager
async def lifespan(app: FastAPI):
    redis_client = Redis.from_url(
        os.getenv("REDIS_URL", "redis://redis:6379/0"),
        decode_responses=False
    )
    
    try:
        await redis_client.ping()
        
        async with httpx.AsyncClient(timeout=5.0) as origin_client:
            app.state.origin_client = origin_client
            
            capacity_bytes = int(os.getenv("CACHE_CAPACITY_BYTES", "50000"))
            cache_policy = os.getenv("CACHE_POLICY", "lru").strip().lower()
            if cache_policy not in {"lru", "reuse-aware-lru"}:
                raise ValueError(f"Unknown cache policy: {cache_policy!r}")
            
            predictor_name = os.getenv("PREFETCH_PREDICTOR", "logistic").strip().lower()
            max_prefetch = int(os.getenv("PREFETCH_MAX_CANDIDATES", "3"))
            train_fraction = float(os.getenv("PREFETCH_TRAIN_FRACTION", "0.8"))
            
            prefetch_enabled = (
                os.getenv("PREFETCH_ENABLED", "false").lower()
                in {"true", "1", "yes"}
            )
            
            if cache_policy == "reuse-aware-lru" and not prefetch_enabled:
                raise ValueError("This reuse calibration requires prefetch")
            
            reuse_estimator = None
            
            if prefetch_enabled:
                if not 0 < train_fraction <= 0.8:
                    raise ValueError("PREFETCH_TRAIN_FRACTION must be in (0, 0.8]")
                if max_prefetch <= 0:
                    raise ValueError("PREFETCH_MAX_CANDIDATES must be positive")
                
                trace = TraceService.load_csv(
                    os.getenv("PREFETCH_TRAIN_TRACE", "data/traces/web_workload.csv")
                )
                train_trace = trace[:int(len(trace) * train_fraction)]
                catalog_trace = trace[:int(len(trace) * 0.8)]
                
                if len(train_trace) <= 3:
                    raise ValueError("Predictor training trace is too short")
                
                if cache_policy == "reuse-aware-lru":
                    reuse_estimator = load_reuse_estimator(
                        Path(f"results/calibration/http_reuse_{capacity_bytes}.json"),
                        expected={
                            "schema_version": 1,
                            "capacity_bytes": capacity_bytes,
                            "trace_sha256": TraceService.build_metadata(
                                catalog_trace,
                                source="web_workload",
                                source_format="csv",
                            )["sha256"],
                            "predictor": predictor_name,
                            "predictor_train_requests": len(train_trace),
                            "history_size": 3,
                            "max_candidates": max_prefetch,
                            "probability_threshold": 0.2,
                            "reuse_horizon": 10,
                        },
                    )
            
            app.state.cache_policy = cache_policy
                        
            app.state.cache_controller = HttpCacheController(
                redis_client=RedisCacheStorage(redis_client),
                origin_client=origin_client,
                capacity_bytes=capacity_bytes,
                origin_url=os.getenv(
                    "ORIGIN_URL",
                    "http://origin:8001",
                ),
                reuse_estimator=reuse_estimator,
            )
            
            
            app.state.prefetch_config = None
            app.state.prefetch_executor = None
            app.state.resource_mapper = None
            
            executor = None
            
            if prefetch_enabled:
                from app.services.predictor import LogisticRegressionPredictor
                
                if predictor_name == "logistic":
                    predictor = LogisticRegressionPredictor(
                        history_size=3,
                        random_state=42,
                    )
                elif predictor_name == "frequency":
                    predictor = FrequencyPredictor(history_size=3)
                else:
                    raise ValueError(f"Unknown prefetch predictor: {predictor_name!r}")
                
                if max_prefetch <= 0:
                    raise ValueError("PREFETCH_MAX_CANDIDATES must be positive")
                
                predictor.fit(train_trace)
                
                mapper = ResourcePathMapper(
                    access.resource_id
                    for access in catalog_trace
                )
                
                initial_history = [
                    mapper.http_path(access.resource_id)
                    for access in train_trace[-predictor.history_size:]
                ]
                
                mapped_predictor = PathMappedPredictor(
                    predictor=predictor,
                    mapper=mapper
                )
                
                coordinator = HttpPrefetchCoordinator(
                    predictor=mapped_predictor,
                    history_size=predictor.history_size,
                    initial_history=initial_history,
                    probability_threshold=0.2,
                    max_prefetch=max_prefetch,
                )
                
                executor = HttpPrefetchExecutor(
                    coordinator=coordinator,
                    cache=app.state.cache_controller,
                    max_queue_size=256,
                    prefetch_workers=2,
                )
                
                executor.start()
                
                app.state.prefetch_config = {
                    "predictor": predictor_name,
                    "max_candidates": max_prefetch,
                }
                
                print(
                    f"Prefetch enabled: predictor={predictor_name}, "
                    f"top_k={max_prefetch}",
                    flush=True,
                )
                
                app.state.prefetch_executor = executor
                app.state.resource_mapper = mapper
            
            cache_metrics = CacheMetricsCollector(
                app.state.cache_controller,
                cache_policy,
            )
            REGISTRY.register(cache_metrics)
            
            try:
                yield
            finally:
                REGISTRY.unregister(cache_metrics)
                if executor is not None:
                    await executor.stop()
    
    finally:
        await redis_client.aclose()
    

app = FastAPI(
    title="CacheLab API",
    description="Experimental platform for intelligent caching and prefetching methods",
    version="0.1.0",
    lifespan=lifespan
)

experiment_control_enabled = (
    os.getenv(
        "EXPERIMENT_CONTROL_ENABLED",
        "false"
    ).lower()
    in {"true", "1", "yes"}
)

if experiment_control_enabled:
    app.include_router(experiment_router)

app.include_router(health_router)
app.include_router(resources_router)

@app.get("/")
async def root() -> dict[str, str]:
    return {
        "name": "CacheLab API",
        "version": "0.1.0",
        "status": "running",
    }

Instrumentator(
    excluded_handlers=[
        r"^/metrics$",
        r"^/api/health$",
        r"^/api/resources/stats$",
        r"^/api/experiment/",
    ],
).add(
    metrics.default(),
    resource_request_duration(),
).instrument(app).expose(app, include_in_schema=False)