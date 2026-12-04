import httpx
import os

from contextlib import asynccontextmanager
from redis.asyncio import Redis
from fastapi import FastAPI

from app.api.routes.health import router as health_router
from app.api.routes.resources import router as resources_router
from app.api.routes.experiment import router as experiment_router
from app.services.http_cache_controller import HttpCacheController
from app.services.redis_cache_storage import RedisCacheStorage
from app.services.http_prefetch_coordinator import HttpPrefetchCoordinator
from app.services.http_prefetch_executor import HttpPrefetchExecutor
from app.services.resource_path_mapper import PathMappedPredictor, ResourcePathMapper
from app.services.frequency_predictor import FrequencyPredictor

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
            
            app.state.cache_controller = HttpCacheController(
                redis_client=RedisCacheStorage(redis_client),
                origin_client=origin_client,
                capacity_bytes=int(os.getenv("CACHE_CAPACITY_BYTES", "50000")),
                origin_url=os.getenv(
                    "ORIGIN_URL",
                    "http://origin:8001",
                )
            )
            
            
            app.state.prefetch_config = None
            app.state.prefetch_executor = None
            app.state.resource_mapper = None
            
            prefetch_enabled = (
                os.getenv("PREFETCH_ENABLED", "false").lower()
                in {"true", "1", "yes"}
            )
            
            executor = None
            
            if prefetch_enabled:
                from app.services.predictor import LogisticRegressionPredictor
                from app.services.trace_service import TraceService
                
                trace = TraceService.load_csv(
                    os.getenv(
                        "PREFETCH_TRAIN_TRACE",
                        "data/traces/web_workload.csv",
                    )
                )
                
                split_index = int(len(trace) * 0.8)
                train_trace = trace[:split_index]
                
                predictor_name = os.getenv(
                    "PREFETCH_PREDICTOR", "logistic"
                ).strip().lower()
                
                if predictor_name == "logistic":
                    predictor = LogisticRegressionPredictor(
                        history_size=3,
                        random_state=42,
                    )
                elif predictor_name == "frequency":
                    predictor = FrequencyPredictor(history_size=3)
                else:
                    raise ValueError(f"Unknown prefetch predictor: {predictor_name!r}")
                
                max_prefetch = int(os.getenv("PREFETCH_MAX_CANDIDATES", "3"))
                if max_prefetch <= 0:
                    raise ValueError("PREFETCH_MAX_CANDIDATES must be positive")
                
                predictor.fit(train_trace)
                
                mapper = ResourcePathMapper(
                    access.resource_id
                    for access in train_trace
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
            
            try:
                yield
            finally:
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