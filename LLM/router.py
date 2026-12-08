"""Intelligent Multi-Model Router: capability × complexity × cost × latency × availability."""
from __future__ import annotations

import asyncio
import random
import time
from typing import Any, Callable, Optional, Type

from pydantic import BaseModel

from .health import HealthTracker
from .observability import trace_llm_call
from .providers import LLMResponse, ProviderError, classify_provider_error
from .registry import ModelRegistry, ModelSpec

_COMPLEXITY_RANK = {'low': 1, 'medium': 2, 'high': 3}


class ModelRouter:
    """Selects and executes the best configured model for a task with automatic fallback."""

    def __init__(
        self,
        registry: Optional[ModelRegistry] = None,
        health: Optional[HealthTracker] = None,
        *,
        verify_model_catalog: bool = False,
        max_retries_per_model: int = 0,
        request_timeout_seconds: float = 25.0,
        allowed_providers: Optional[set[str]] = None,
    ):
        self.registry = registry or ModelRegistry()
        self.health = health or HealthTracker()
        self.verify_model_catalog = verify_model_catalog
        self.max_retries_per_model = max(0, min(max_retries_per_model, 3))
        self.request_timeout_seconds = max(1.0, min(request_timeout_seconds, 120.0))
        self.allowed_providers = allowed_providers
        self._active_model: Optional[str] = None

    @staticmethod
    def _backoff_delay(attempt: int) -> float:
        base = min(1.5, 0.25 * (2**attempt))
        return min(2.0, base + random.uniform(0.0, min(0.25, base / 2)))

    @staticmethod
    def _provider_error(error: Exception, spec: ModelSpec) -> ProviderError:
        if isinstance(error, ProviderError):
            return error
        status_code, retryable = classify_provider_error(error)
        return ProviderError(
            str(error).splitlines()[0][:240],
            provider=spec.provider,
            model=spec.model_name,
            status_code=status_code,
            retryable=retryable,
        )

    def _configured_models(self) -> list[ModelSpec]:
        if self.verify_model_catalog:
            return self.registry.verified_configured_models()
        return self.registry.configured_models()

    def rank_candidates(
        self,
        *,
        task: str = 'general',
        complexity: str = 'medium',
        require_structured: bool = False,
        prefer_low_cost: bool = False,
        preferred_model_id: Optional[str] = None,
    ) -> list[tuple[ModelSpec, float]]:
        configured = self._configured_models()
        if self.allowed_providers is not None:
            configured = [
                model for model in configured if model.provider in self.allowed_providers
            ]
        if not configured:
            return []

        req_rank = _COMPLEXITY_RANK.get(complexity, 2)
        scored: list[tuple[ModelSpec, float]] = []

        for spec in configured:
            if not self.health.is_available(spec.id):
                continue
            if require_structured and not spec.supports_structured_output:
                continue

            score = 0.0
            # Explicit preference bonus
            if preferred_model_id and preferred_model_id in (spec.id, spec.model_name):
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

            scored.append((spec, round(score, 2)))

        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored

    def _execute_candidates(
        self,
        candidates: list[tuple[ModelSpec, float]],
        *,
        task: str,
        structured: bool,
        call: Callable[[Any, ModelSpec], LLMResponse],
        max_retries: Optional[int] = None,
    ) -> LLMResponse:
        last_error: Optional[ProviderError] = None
        retry_limit = (
            self.max_retries_per_model
            if max_retries is None
            else max(0, min(max_retries, 3))
        )
        # Cap failover chain to the top 3 fastest healthy models so total request time stays well under proxy timeouts
        for spec, _score in candidates[:3]:
            try:
                provider = self.registry.build_provider(spec.provider)
            except Exception as exc:  # noqa: BLE001
                last_error = self._provider_error(exc, spec)
                self.health.record_failure(spec.id, str(last_error))
                continue

            trace_name = (
                f'briefmind.router.structured.{task}'
                if structured
                else f'briefmind.router.{task}'
            )
            with trace_llm_call(
                trace_name,
                metadata={'model_id': spec.id, 'provider': spec.provider, 'model': spec.model_name},
                inputs={'task': task, 'structured': structured},
            ):
                for attempt in range(retry_limit + 1):
                    started = time.perf_counter()
                    try:
                        response = call(provider, spec)
                        self.health.record_success(
                            spec.id,
                            response.latency_ms or (time.perf_counter() - started) * 1000,
                        )
                        self._active_model = f'{spec.provider}:{spec.model_name}'
                        return response
                    except Exception as exc:  # noqa: BLE001
                        error = self._provider_error(exc, spec)
                        self.health.record_failure(spec.id, str(error))
                        last_error = error
                        if not error.retryable or attempt >= retry_limit:
                            break
                        time.sleep(self._backoff_delay(attempt))

        message = (
            f'All configured {"structured " if structured else ""}models failed '
            f'for task "{task}"'
        )
        if last_error:
            message += f': {last_error}'
        raise ProviderError(
            message,
            status_code=last_error.status_code if last_error else 503,
            retryable=bool(last_error and last_error.retryable),
        )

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
        max_retries: Optional[int] = None,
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
                'No verified LLM model is available. Configure a Gemini or NVIDIA NIM credential and check provider availability.',
                status_code=503,
            )

        return self._execute_candidates(
            candidates,
            task=task,
            structured=False,
            call=lambda provider, spec: provider.generate_text(
                model=spec.model_name,
                prompt=prompt,
                system_instruction=system_instruction,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
            ),
            max_retries=max_retries,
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
        prefer_low_cost: bool = False,
        preferred_model_id: Optional[str] = None,
        max_retries: Optional[int] = None,
    ) -> LLMResponse:
        candidates = self.rank_candidates(
            task=task,
            complexity=complexity,
            require_structured=True,
            prefer_low_cost=prefer_low_cost,
            preferred_model_id=preferred_model_id,
        )
        if not candidates:
            raise ProviderError(
                'No verified structured-output LLM model is available.',
                status_code=503,
            )

        return self._execute_candidates(
            candidates,
            task=task,
            structured=True,
            call=lambda provider, spec: provider.generate_structured(
                model=spec.model_name,
                prompt=prompt,
                response_model=response_model,
                system_instruction=system_instruction,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
            ),
            max_retries=max_retries,
        )

    def build_agent_chat_model(
        self,
        *,
        tools: list[Any],
        task: str = 'general',
        complexity: str = 'high',
        temperature: float = 0.2,
        preferred_model_id: Optional[str] = None,
    ) -> tuple[Any, dict[str, str]]:
        """Build a LangGraph-compatible model chain with retries before any tool can execute."""
        try:
            from langchain_core.runnables import RunnableLambda
        except ImportError as exc:
            raise ProviderError(
                'LangChain runnable support is not installed.',
                status_code=503,
            ) from exc

        class ToolBoundRunnable(RunnableLambda):
            def bind_tools(self, _tools: list[Any], **_kwargs: Any) -> Any:
                return self

        candidates = self.rank_candidates(
            task=task,
            complexity=complexity,
            preferred_model_id=preferred_model_id,
        )
        if not candidates:
            raise ProviderError(
                'No verified agent model is available for this task.',
                status_code=503,
            )

        model_runnables = []
        model_usage: dict[str, str] = {}
        creation_errors: list[ProviderError] = []
        for model_spec, _score in candidates:
            provider_spec = self.registry.providers[model_spec.provider]
            try:
                api_key = provider_spec.resolve_api_key()
                if provider_spec.protocol == 'gemini':
                    from langchain_google_genai import ChatGoogleGenerativeAI

                    chat_model = ChatGoogleGenerativeAI(
                        model=model_spec.model_name,
                        google_api_key=api_key,
                        temperature=temperature,
                        timeout=self.request_timeout_seconds,
                        max_retries=0,
                    )
                else:
                    from langchain_openai import ChatOpenAI

                    chat_model = ChatOpenAI(
                        model=model_spec.model_name,
                        api_key=api_key,
                        base_url=provider_spec.resolve_base_url(),
                        temperature=temperature,
                        timeout=self.request_timeout_seconds,
                        max_retries=0,
                    )
                bound_model = chat_model.bind_tools(tools)
            except Exception as exc:  # noqa: BLE001
                error = self._provider_error(exc, model_spec)
                self.health.record_failure(model_spec.id, str(error))
                creation_errors.append(error)
                continue

            async def invoke_async(
                messages: Any,
                config: Any = None,
                *,
                model: Any = bound_model,
                spec: ModelSpec = model_spec,
            ) -> Any:
                if not self.health.is_available(spec.id):
                    raise ProviderError(
                        f'Circuit breaker is open for {spec.provider}:{spec.model_name}.',
                        provider=spec.provider,
                        model=spec.model_name,
                        status_code=503,
                    )
                for attempt in range(self.max_retries_per_model + 1):
                    started = time.perf_counter()
                    try:
                        with trace_llm_call(
                            f'briefmind.router.agent.{task}',
                            metadata={
                                'model_id': spec.id,
                                'provider': spec.provider,
                                'model': spec.model_name,
                            },
                            inputs={'task': task},
                        ):
                            call = model.ainvoke(messages, config=config) if config else model.ainvoke(messages)
                            result = await asyncio.wait_for(
                                call,
                                timeout=self.request_timeout_seconds,
                            )
                        self.health.record_success(
                            spec.id,
                            (time.perf_counter() - started) * 1000,
                        )
                        self._active_model = f'{spec.provider}:{spec.model_name}'
                        model_usage['model_used'] = f'{spec.provider}:{spec.model_name}'
                        return result
                    except Exception as exc:  # noqa: BLE001
                        error = self._provider_error(exc, spec)
                        self.health.record_failure(spec.id, str(error))
                        if not error.retryable or attempt >= self.max_retries_per_model:
                            raise error from exc
                        await asyncio.sleep(self._backoff_delay(attempt))

            def invoke_sync(
                messages: Any,
                config: Any = None,
                *,
                model: Any = bound_model,
                spec: ModelSpec = model_spec,
            ) -> Any:
                if not self.health.is_available(spec.id):
                    raise ProviderError(
                        f'Circuit breaker is open for {spec.provider}:{spec.model_name}.',
                        provider=spec.provider,
                        model=spec.model_name,
                        status_code=503,
                    )
                for attempt in range(self.max_retries_per_model + 1):
                    started = time.perf_counter()
                    try:
                        with trace_llm_call(
                            f'briefmind.router.agent.{task}',
                            metadata={
                                'model_id': spec.id,
                                'provider': spec.provider,
                                'model': spec.model_name,
                            },
                            inputs={'task': task},
                        ):
                            result = (
                                model.invoke(messages, config=config)
                                if config
                                else model.invoke(messages)
                            )
                        self.health.record_success(
                            spec.id,
                            (time.perf_counter() - started) * 1000,
                        )
                        self._active_model = f'{spec.provider}:{spec.model_name}'
                        model_usage['model_used'] = f'{spec.provider}:{spec.model_name}'
                        return result
                    except Exception as exc:  # noqa: BLE001
                        error = self._provider_error(exc, spec)
                        self.health.record_failure(spec.id, str(error))
                        if not error.retryable or attempt >= self.max_retries_per_model:
                            raise error from exc
                        time.sleep(self._backoff_delay(attempt))

            model_runnables.append(
                RunnableLambda(
                    invoke_sync,
                    afunc=invoke_async,
                    name=f'briefmind-{model_spec.provider}-{model_spec.id}',
                )
            )

        if not model_runnables:
            message = 'No compatible LangGraph provider model could be initialized.'
            if creation_errors:
                message += f' {creation_errors[-1]}'
            raise ProviderError(message, status_code=503)

        route = model_runnables[0]
        if len(model_runnables) > 1:
            route = route.with_fallbacks(
                model_runnables[1:],
                exceptions_to_handle=(ProviderError,),
            )

        def invoke_route(messages: Any, config: Any = None) -> Any:
            return route.invoke(messages, config=config) if config else route.invoke(messages)

        async def invoke_route_async(messages: Any, config: Any = None) -> Any:
            if config:
                return await route.ainvoke(messages, config=config)
            return await route.ainvoke(messages)

        return (
            ToolBoundRunnable(
                invoke_route,
                afunc=invoke_route_async,
                name='briefmind-provider-fallback',
            ),
            model_usage,
        )

    def status(self) -> dict[str, Any]:
        return {
            **self.registry.status_summary(),
            'health': self.health.snapshot(),
            'active_model': self._active_model,
        }


_DEFAULT_ROUTER: Optional[ModelRouter] = None


def get_router() -> ModelRouter:
    global _DEFAULT_ROUTER
    if _DEFAULT_ROUTER is None:
        _DEFAULT_ROUTER = ModelRouter(allowed_providers={'gemini', 'nvidia'})
    return _DEFAULT_ROUTER
