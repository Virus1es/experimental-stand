import pytest

from app.services.reuse_estimator import ReuseEstimator, ReuseObservation
from app.strategies.reuse_eviction import (
    EvictionCandidate,
    select_eviction_candidate,
)
from app.models.access import ResourseAccess
from app.services.reuse_observations import CacheInsertion, build_reuse_observations


def test_eviction_prioritizes_reuse_score_and_breaks_ties_by_recency():
    candidates = [
        EvictionCandidate("old_but_likely_to_return", 0.8, 1),
        EvictionCandidate("newer_low_score", 0.2, 5),
        EvictionCandidate("older_low_score", 0.2, 3),
    ]

    victim = select_eviction_candidate(candidates)

    assert victim is not None
    assert victim.resource_id == "older_low_score"

def test_learned_reuse_scores_change_eviction_choice():
    estimator = ReuseEstimator().fit([
        ReuseObservation(prefetched=False, reused=True),
        ReuseObservation(prefetched=False, reused=True),
        ReuseObservation(prefetched=False, reused=False),
        ReuseObservation(prefetched=True, reused=False),
        ReuseObservation(prefetched=True, reused=False),
    ])

    demand_score = estimator.predict(prefetched=False)
    prefetch_score = estimator.predict(prefetched=True)

    assert demand_score == pytest.approx(0.60)
    assert prefetch_score == pytest.approx(0.25)

    victim = select_eviction_candidate([
        EvictionCandidate("older_demand", demand_score, 1),
        EvictionCandidate("newer_prefetch", prefetch_score, 2),
    ])

    assert victim is not None
    assert victim.resource_id == "newer_prefetch"

def test_reuse_labels_use_only_complete_windows_after_insertion():
    trace = [
        ResourseAccess(timestamp_ms=index, resource_id=resource_id, size_bytes=100)
        for index, resource_id in enumerate(["A", "B", "A", "C", "D", "E"])
    ]

    observations = build_reuse_observations(
        trace,
        [
            CacheInsertion("A", after_request_index=0, prefetched=False),
            CacheInsertion("B", after_request_index=1, prefetched=False),
            CacheInsertion("D", after_request_index=2, prefetched=True),
            CacheInsertion("E", after_request_index=4, prefetched=True),
        ],
        horizon=2,
    )

    assert observations == [
        ReuseObservation(prefetched=False, reused=True),
        ReuseObservation(prefetched=False, reused=False),
        ReuseObservation(prefetched=True, reused=True),
    ]