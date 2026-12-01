import pytest

from app.models.access import ResourseAccess
from app.services.frequency_predictor import FrequencyPredictor


def test_frequency_predictor_uses_observed_transition_probabilities():
    resource_ids = ["A", "B", "C", "A", "B", "D", "A", "B", "C"]
    trace = [
        ResourseAccess(
            timestamp_ms=index,
            resource_id=resource_id,
            size_bytes=1000,
        )
        for index, resource_id in enumerate(resource_ids)
    ]
    predictor = FrequencyPredictor(history_size=2).fit(trace)

    predictions = predictor.predict_next(["A", "B"], top_k=1)

    assert len(predictions) == 1
    assert predictions[0].resource_id == "C"
    assert predictions[0].probability == pytest.approx(2 / 3)
    assert predictor.predict_next(["X", "Y"]) == []