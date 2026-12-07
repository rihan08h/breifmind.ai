"""Intelligent Multi-Model Router: capability × complexity × cost × latency × availability."""
from __future__ import annotations

from typing import Any, Optional, Type

from pydantic import BaseModel

from .health import HealthTracker
from .observability import trace_llm_call
from .providers import LLMResponse, ProviderError
from .registry import ModelRegistry, ModelSpec

_COMPLEXITY_RANK = {'low': 1, 'medium': 2, 'high': 3}


class ModelRouter:
    """Selects and executes the best configured model for a task with automatic fallback."""

    def __init__(
        self,
        registry: Optional[ModelRegistry] = None,
        health: Optional[HealthTracker] = None,
    ):
        self.registry = registry or ModelRegistry()
        self.health = health or HealthTracker()

    def rank_candidates(
        self,
        *,
        task: str = 'general',
        complexity: str = 'medium',
        require_structured: bool = False,
        prefer_low_cost: bool = False,
        preferred_model_id: Optional[str] = None,
    ) -> list[tuple[ModelSpec, float]]:
        configured = self.registry.configured_models()
        if not configured:
            return []

        req_rank = _COMPLEXITY_RANK.get(complexity, 2)
        scored: list[tuple[ModelSpec, float]] = []

        for spec in configured:
            if require_structured and not spec.supports_structured_output:
                continue

            score = 0.0
            # Explicit preference bonus
            if preferred_model_id and spec.id == preferred_model_id:
                score += 50.0

            # Capability match
            if task in spec.capabilities:
                score += 40.0
            elif 'general' in spec.capabilities:
                score += 15.0

            # Complexity alignment
            spec_rank = _COMPLEXITY_RANK.get(spec.complexity, 2)
            if spec_rank >= req_rank:
                score += 20.0 - (spec_rank - req_rank) * 3.0
            else:
                score -= (req_rank - spec_rank) * 15.0

            # Cost factor (lower cost scores higher)
            cost_weight = 12.0 if prefer_low_cost else 4.0
            score -= min(spec.blended_cost, 10.0) * cost_weight

            # Observed rolling latency penalty
            p50 = self.health.p50_latency_ms(spec.id)
            if p50 is not None:
                score -= min(p50 / 1000.0, 15.0) * 1.5

            # Availability / circuit breaker
            if not self.health.is_available(spec.id):
                score -= 100.0

            scored.append((spec, round(score, 2)))

        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored

    def generate_text(
        self,
        *,
        prompt: str,
        task: str = 'general',
        complexity: str = 'medium',
        system_instruction: Optional[str] = None,
        temperature: float = 0.2,
        max_output_tokens: int = 4096,
        prefer_low_cost: bool = False,
        preferred_model_id: Optional[str] = None,
    ) -> LLMResponse:
        candidates = self.rank_candidates(
            task=task,
            complexity=complexity,
            require_structured=False,
            prefer_low_cost=prefer_low_cost,
            preferred_model_id=preferred_model_id,
        )
        if not candidates:
            raise ProviderError(
                'No LLM provider is configured. Set GEMINI_API_KEY (or another provider key) in backend/.env.',
                status_code=503,
            )

        last_err: Optional[Exception] = None
        for spec, _score in candidates:
            provider = self.registry.build_provider(spec.provider)
            with trace_llm_call(
                f'briefmind.router.{task}',
                metadata={'model_id': spec.id, 'provider': spec.provider, 'model': spec.model_name},
                inputs={'task': task, 'complexity': complexity},
            ):
                try:
                    res = provider.generate_text(
                        model=spec.model_name,
                        prompt=prompt,
                        system_instruction=system_instruction,
                        temperature=temperature,
                        max_output_tokens=max_output_tokens,
                    )
                    self.health.record_success(spec.id, res.latency_ms)
                    return res
                except ProviderError as exc:
                    self.health.record_failure(spec.id, str(exc))
                    last_err = exc
                    continue

        raise ProviderError(
            f'All configured models failed for task "{task}": {last_err}',
            status_code=getattr(last_err, 'status_code', 502),
        )

    def generate_structured(
        self,
        *,
        prompt: str,
        response_model: Type[BaseModel],
        task: str = 'general',
        complexity: str = 'medium',
        system_instruction: Optional[str] = None,
        temperature: float = 0.2,
        max_output_tokens: int = 8192,
        preferred_model_id: Optional[str] = None,
    ) -> LLMResponse:
        candidates = self.rank_candidates(
            task=task,
            complexity=complexity,
            require_structured=True,
            preferred_model_id=preferred_model_id,
        )
        if not candidates:
            raise ProviderError(
                'No structured-output LLM provider is configured.',
                status_code=503,
            )

        last_err: Optional[Exception] = None
        for spec, _score in candidates:
            provider = self.registry.build_provider(spec.provider)
            with trace_llm_call(
                f'briefmind.router.structured.{task}',
                metadata={'model_id': spec.id, 'provider': spec.provider, 'model': spec.model_name},
                inputs={'task': task, 'schema': response_model.__name__},
            ):
                try:
                    res = provider.generate_structured(
                        model=spec.model_name,
                        prompt=prompt,
                        response_model=response_model,
                        system_instruction=system_instruction,
                        temperature=temperature,
                        max_output_tokens=max_output_tokens,
                    )
                    self.health.record_success(spec.id, res.latency_ms)
                    return res
                except ProviderError as exc:
                    self.health.record_failure(spec.id, str(exc))
                    last_err = exc
                    continue

        raise ProviderError(
            f'All configured structured models failed for task "{task}": {last_err}',
            status_code=getattr(last_err, 'status_code', 502),
        )

    def status(self) -> dict[str, Any]:
        return {
            **self.registry.status_summary(),
            'health': self.health.snapshot(),
        }


_DEFAULT_ROUTER: Optional[ModelRouter] = None


def get_router() -> ModelRouter:
    global _DEFAULT_ROUTER
    if _DEFAULT_ROUTER is None:
        _DEFAULT_ROUTER = ModelRouter()
    return _DEFAULT_ROUTER
