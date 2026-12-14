from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence

from app.models.access import ResourseAccess
from app.models.prediction import ResourcePrediction

class FrequencyPredictor:
    """Прогназирует следующий ресурс по частоте попадания в трассе"""
    
    def __init__(self, history_size: int = 3) -> None:
        if history_size <= 0: 
            raise ValueError("history_size must be positive")
        
        self.history_size = history_size
        self._transitions: dict[tuple[str, ...], Counter[str]] = {}
    
    def fit(self, trace: Iterable[ResourseAccess]) -> FrequencyPredictor:
        resource_ids = [access.resource_id for access in trace]
        
        if len(resource_ids) <= self.history_size:
            raise ValueError("Training trace must be longer than history_size")
        
        transitions: defaultdict[tuple[str, ...], Counter[str]] = defaultdict(Counter)
        
        for index in range(self.history_size, len(resource_ids)):
            context = tuple(resource_ids[index - self.history_size:index])
            next_resource = resource_ids[index]
            transitions[context][next_resource] += 1
        
        self._transitions = dict(transitions)
        return self
    
    def predict_next(self, history: Sequence[str], top_k: int = 3) -> list[ResourcePrediction]:
        if not self._transitions:
            raise RuntimeError("Predictor must be fitted before prediction")
        
        if top_k <= 0:
            raise ValueError("top_k must be positive")
        
        context = tuple(history[-self.history_size:])
        counts = self._transitions.get(context)
        
        if not counts:
            return []
        
        total = sum(counts.values())
        
        ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        
        return [
            ResourcePrediction(
                resource_id=resource_id,
                probability=count / total,
            )
            for resource_id, count in ranked[:top_k]
        ]
