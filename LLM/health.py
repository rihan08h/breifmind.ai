"""Rolling latency tracker and circuit breaker for LLM models."""
from __future__ import annotations

import statistics
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class ModelHealthState:
    latencies_ms: deque[float] = field(default_factory=lambda: deque(maxlen=30))
    consecutive_failures: int = 0
    total_successes: int = 0
    total_failures: int = 0
    circuit_open_until: float = 0.0
    last_error: Optional[str] = None

    def is_available(self, now: Optional[float] = None) -> bool:
        ts = time.time() if now is None else now
        return ts >= self.circuit_open_until

    def p50_latency_ms(self) -> Optional[float]:
        if not self.latencies_ms:
            return None
        return round(statistics.median(self.latencies_ms), 1)


class HealthTracker:
    def __init__(self, failure_threshold: int = 3, cooldown_seconds: float = 90.0):
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self._states: dict[str, ModelHealthState] = {}

    def _state(self, model_id: str) -> ModelHealthState:
        if model_id not in self._states:
            self._states[model_id] = ModelHealthState()
        return self._states[model_id]

    def record_success(self, model_id: str, latency_ms: float) -> None:
        st = self._state(model_id)
        st.latencies_ms.append(latency_ms)
        st.consecutive_failures = 0
        st.total_successes += 1
        st.circuit_open_until = 0.0
        st.last_error = None

    def record_failure(
        self,
        model_id: str,
        error: str,
        *,
        open_immediately: bool = False,
        cooldown_seconds: Optional[float] = None,
    ) -> None:
        st = self._state(model_id)
        st.consecutive_failures += 1
        st.total_failures += 1
        st.last_error = error[:240]
        if open_immediately or st.consecutive_failures >= self.failure_threshold:
            cooldown = self.cooldown_seconds if cooldown_seconds is None else cooldown_seconds
            st.circuit_open_until = max(st.circuit_open_until, time.time() + cooldown)

    def is_available(self, model_id: str) -> bool:
        return self._state(model_id).is_available()

    def p50_latency_ms(self, model_id: str) -> Optional[float]:
        return self._state(model_id).p50_latency_ms()

    def snapshot(self) -> dict[str, Any]:
        return {
            mid: {
                'available': st.is_available(),
                'p50_latency_ms': st.p50_latency_ms(),
                'total_successes': st.total_successes,
                'total_failures': st.total_failures,
                'consecutive_failures': st.consecutive_failures,
                'last_error': st.last_error,
            }
            for mid, st in self._states.items()
        }
