import argparse

from app.models.experiment import ExperimentConfig
from app.services.frequency_predictor import FrequencyPredictor
from app.services.prefetch_experiment_runner import PrefetchExperimentRunner
from app.services.reuse_estimator import ReuseEstimator
from app.services.reuse_observations import CacheInsertion, build_reuse_observations
from app.services.trace_service import TraceService

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--capacity", type=int, default=20)
    args = parser.parse_args()
    
    if args.capacity <= 0:
        parser.error("--capacity must be positive")
    
    trace = TraceService.load_csv("data/traces/web_workload.csv")
    train_end = int(len(trace) * 0.64)
    calibration_end = int(len(trace) * 0.80)
    
    train_trace = trace[:train_end]
    calibration_trace = trace[train_end:calibration_end]
    evaluation_trace = trace[calibration_end:]
    insertions: list[CacheInsertion] = []
    
    PrefetchExperimentRunner().run(
        train_trace=train_trace,
        test_trace=calibration_trace,
        config=ExperimentConfig(strategy="lru", capacity=args.capacity),
        predictor=FrequencyPredictor(history_size=3),
        probability_threshold=0.2,
        max_prefetch=1,
        on_cache_insertion=insertions.append
    )
    
    horizon = 10
    
    observations = build_reuse_observations(
        calibration_trace,
        insertions,
        horizon=horizon,
    )
    estimator = ReuseEstimator().fit(observations)
    
    print(f"Predictor training requests: {len(train_trace)}")
    print(f"Calibration requests: {len(calibration_trace)}")
    print(f"Cache capacity: {args.capacity} objects")
    print(f"Cache insertions: {len(insertions)}")
    print(f"Excluded incomplete windows: {len(insertions) - len(observations)}")
    print(f"Reuse horizon: {horizon} requests")
    
    for label, prefetched in (("Demand", False), ("Prefetch", True)):
        group = [
            observation
            for observation in observations
            if observation.prefetched == prefetched
        ]
        
        reused = sum(observation.reused for observation in group)
        probability = estimator.predict(prefetched=prefetched)
        
        print(
            f"{label}: observations={len(group)}, "
            f"reused={reused}, estimated_probability={probability:.2%}"
        )
    
    print(f"\nEvaluation requests: {len(evaluation_trace)}")
    print(
        f"{'Strategy':<17} {'Hit rate':>9} {'Model':>9} "
        f"{'Origin req':>10} {'Origin bytes':>13} "
        f"{'Loaded':>6} {'Useful':>6} {'Evicted':>7}"
    )
    
    runner = PrefetchExperimentRunner()
    
    for strategy, reuse_model in (("lru", None), ("reuse-aware-lru", estimator)):
        result = runner.run(
            train_trace=train_trace,
            test_trace=evaluation_trace,
            config=ExperimentConfig(strategy=strategy, capacity=args.capacity),
            predictor=FrequencyPredictor(history_size=3),
            probability_threshold=0.2,
            max_prefetch=1,
            reuse_estimator=reuse_model
        )
        
        experiment = result.experiment
        prefetch = result.prefetch
        
        print(
            f"{strategy:<17} {experiment.hit_rate:>9.2%} "
            f"{experiment.average_latency_ms:>9.2f} "
            f"{experiment.origin_requests:>10} {experiment.origin_bytes:>13} "
            f"{prefetch.prefetch_count:>6} {prefetch.prefetch_hits:>6} "
            f"{prefetch.prefetch_wasted_evictions:>7}"
        )

if __name__ == "__main__":
    main()
    
    
    