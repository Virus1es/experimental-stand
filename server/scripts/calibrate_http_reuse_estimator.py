import argparse
import asyncio
import httpx
import json

from dataclasses import asdict
from pathlib import Path

from app.services.frequency_predictor import FrequencyPredictor
from app.services.http_cache_controller import HttpCacheController
from app.services.http_prefetch_coordinator import HttpPrefetchCoordinator
from app.services.resource_path_mapper import PathMappedPredictor, ResourcePathMapper
from app.services.reuse_estimator import ReuseEstimator
from app.services.reuse_observations import CacheInsertion, build_reuse_observations
from app.services.trace_service import TraceService

class MemoryCacheStorage:
    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        
    async def get(self, key: str) -> bytes | None:
        return self.data.get(key)
    
    async def set(self, key: str, value: bytes) -> None:
        self.data[key] = value
    
    async def delete(self, key: str) -> None:
        self.data.pop(key, None)

async def calibrate(capacity_bytes: int) -> None:
    trace = TraceService.load_csv("data/traces/web_workload.csv")
    train_end = int(len(trace) * 0.64)
    calibration_end = int(len(trace) * 0.80)
    
    train_trace = trace[:train_end]
    calibration_trace = trace[train_end:calibration_end]
    
    mapper = ResourcePathMapper(access.resource_id for access in trace[:calibration_end])
    predictor = FrequencyPredictor(history_size=3).fit(train_trace)
    coordinator = HttpPrefetchCoordinator(
        predictor=PathMappedPredictor(predictor=predictor, mapper=mapper),
        history_size=predictor.history_size,
        initial_history=[
            mapper.http_path(access.resource_id)
            for access in train_trace[-predictor.history_size:]
        ],
        probability_threshold=0.2,
        max_prefetch=1,
    )
    
    storage = MemoryCacheStorage()
    insertions: list[CacheInsertion] = []
    
    print(
        f"Replaying {len(calibration_trace)} requests "
        f"with a {capacity_bytes}-byte cache...",
        flush=True,
    )
    
    async with httpx.AsyncClient(timeout=5.0, trust_env=False) as origin:
        controller = HttpCacheController(
            redis_client=storage,
            origin_client=origin,
            capacity_bytes=capacity_bytes,
            origin_url="http://127.0.0.1:8001",
        )
        
        for request_index, access in enumerate(calibration_trace):
            resource_id = mapper.id_for(access.resource_id)
            misses_before = controller.misses
            
            await controller.get_resource(resource_id)
            
            if controller.misses > misses_before and f"resource:{resource_id}" in storage.data:
                insertions.append(
                    CacheInsertion(
                        resource_id=access.resource_id,
                        after_request_index=request_index,
                        prefetched=False,
                    )
                )
            
            for predicted_id in coordinator.observe_and_select(resource_id):
                if await controller.prefetch_resource(predicted_id):
                    predicted_path = mapper.original_path(f"/api/resources/{predicted_id}")
                    insertions.append(
                        CacheInsertion(
                            resource_id=predicted_path,
                            after_request_index=request_index,
                            prefetched=True,
                        )
                    )
    
    horizon = 10
    observations = build_reuse_observations(calibration_trace, insertions, horizon=horizon)
    estimator = ReuseEstimator().fit(observations)
    
    print(f"Predictor training requests: {len(train_trace)}")
    print(f"Calibration requests: {len(calibration_trace)}")
    print(f"Cache insertions: {len(insertions)}")
    print(f"Excluded incomplete windows: {len(insertions) - len(observations)}")
    print(f"Reuse horizon: {horizon} requests")
    
    for label, prefetched in (("Demand", False), ("Prefetch", True)):
        group = [item for item in observations if item.prefetched == prefetched]
        reused = sum(item.reused for item in group)
        probability = estimator.predict(prefetched=prefetched)
        print(
            f"{label}: observations={len(group)}, reused={reused}, "
            f"estimated_probability={probability:.2%}"
        )
    
    artifact = {
        "schema_version": 1,
        "capacity_bytes": capacity_bytes,
        "trace_sha256": TraceService.build_metadata(
            trace[:calibration_end],
            source="web_workload",
            source_format="csv",
        )["sha256"],
        "predictor": "frequency",
        "predictor_train_requests": len(train_trace),
        "history_size": predictor.history_size,
        "max_candidates": 1,
        "probability_threshold": 0.2,
        "reuse_horizon": horizon,
        "observations": [asdict(item) for item in observations],
    }
    
    output_path = Path(f"results/calibration/http_reuse_{capacity_bytes}.json")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(artifact, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Calibration saved to: {output_path}")

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--capacity-bytes", type=int, default=50_000)
    args = parser.parse_args()
    
    if args.capacity_bytes <= 0:
        parser.error("--capacity-bytes must be poistive")
        
    asyncio.run(calibrate(args.capacity_bytes))

if __name__ == "__main__":
    main()