import argparse

from app.models.experiment import ExperimentConfig
from app.services.experiment_runner import ExperimentRunner
from app.services.prefetch_experiment_runner import PrefetchExperimentRunner
from app.services.predictor import LogisticRegressionPredictor
from app.services.trace_service import TraceService
from app.services.frequency_predictor import FrequencyPredictor

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-prefetch", type=int, choices=(1, 3), default=3)
    args = parser.parse_args()
    
    trace = TraceService.load_csv("data/traces/web_workload.csv")
    
    train_end = int(len(trace) * 0.64)
    validation_end = int(len(trace) * 0.80)
    
    train_trace = trace[:train_end]
    validation_trace = trace[train_end:validation_end]
    
    config = ExperimentConfig(
        strategy="lru",
        capacity=20,
        hit_latency_ms=2.0,
        miss_latency_ms=100.0,
    )
    
    baseline = ExperimentRunner().run(
        validation_trace,
        config
    )
    
    predictors = (
        ("LRU + logistic", LogisticRegressionPredictor(
            history_size=3,
            random_state=42,
        )),
        ("LRU + frequency", FrequencyPredictor(history_size=3)),
    )
    
    runner = PrefetchExperimentRunner()
    
    probability_threshold = 0.2
    max_prefetch = args.max_prefetch
    
    print("\n=== WEB TRACE SIMULATION ===")
    print(f"Training requests: {len(train_trace)}")
    print(f"Validation requests: {len(validation_trace)}")
    print(f"Cache capacity: {config.capacity} objects")
    print(f"Prefetch threshold: {probability_threshold}, top_k: {max_prefetch}")
    
    print(
        f"\n{'Mode':<18} {'Hit rate':>10} {'Model ms':>10} "
        f"{'Origin req':>12} {'Origin bytes':>14} "
        f"{'Loaded':>8} {'Useful':>8}"
    )
    
    print(
        f"{'LRU':<18} {baseline.hit_rate:>10.2%} "
        f"{baseline.average_latency_ms:>10.2f} "
        f"{baseline.origin_requests:>12} {baseline.origin_bytes:>14} "
        f"{0:>8} {0:>8}"
    )
    
    for label, predictor in predictors:
        result = runner.run(
            train_trace=train_trace,
            test_trace=validation_trace,
            config=config,
            predictor=predictor,
            probability_threshold=probability_threshold,
            max_prefetch=max_prefetch,
        )
        
        experiment = result.experiment
        prefetch = result.prefetch

        print(
            f"{label:<18} {experiment.hit_rate:>10.2%} "
            f"{experiment.average_latency_ms:>10.2f} "
            f"{experiment.origin_requests:>12} {experiment.origin_bytes:>14} "
            f"{prefetch.prefetch_count:>8} {prefetch.prefetch_hits:>8}"
        )
    
    print("\n--- Next-request prediction diagnostics ---")
    
    for label, predictor in predictors:
        history_size = predictor.history_size
        history = [
            access.resource_id
            for access in train_trace[-history_size:]
        ]
        
        covered = 0
        passed_threshold = 0
        correct_top1 = 0
        
        for access in validation_trace:
            predictions = predictor.predict_next(history, top_k=max_prefetch)
            
            if predictions:
                covered += 1
                if predictions[0].resource_id == access.resource_id:
                    correct_top1 += 1
            
            if any(
                prediction.probability >= probability_threshold
                for prediction in predictions
            ):
                passed_threshold += 1
            
            history.append(access.resource_id)
            history = history[-history_size:]
        
        total = len(validation_trace)
        print(
            f"{label:<18} "
            f"coverage={covered}/{total}, "
            f"threshold_pass={passed_threshold}/{total}, "
            f"top1_correct={correct_top1}/{total}"
        )
            
if __name__ == "__main__":
    main()