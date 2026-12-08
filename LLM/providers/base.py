"""Base abstractions for BriefMind LLM providers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import re
from typing import Any, Optional, Type

from pydantic import BaseModel


class ProviderError(RuntimeError):
    """Raised when an upstream LLM provider call fails."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = '',
        model: str = '',
        status_code: int = 502,
        retryable: bool = False,
    ):
        super().__init__(message)
        self.provider = provider
        self.model = model
        self.status_code = status_code
        self.retryable = retryable


RETRYABLE_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})


def classify_provider_error(error: Exception) -> tuple[int, bool]:
    """Return an HTTP-like status and whether a failed provider call is transient."""
    status_candidates = (
        getattr(error, 'status_code', None),
        getattr(error, 'code', None),
        getattr(getattr(error, 'response', None), 'status_code', None),
    )
    for candidate in status_candidates:
        try:
            status = int(candidate)
        except (TypeError, ValueError):
            continue
        if status in RETRYABLE_HTTP_STATUSES:
            return status, True
        if 400 <= status < 500:
            return status, status == 404

    detail = str(error).upper()
    match = re.search(r'\b(429|500|502|503|504)\b', detail)
    if match:
        return int(match.group(1)), True
    if 'RESOURCE_EXHAUSTED' in detail or 'RATE LIMIT' in detail:
        return 429, True
    if any(token in detail for token in ('UNAVAILABLE', 'OVERLOADED', 'SERVICE UNAVAILABLE')):
        return 503, True
    if 'INTERNAL' in detail:
        return 500, True
    if any(token in detail for token in ('TIMEOUT', 'TIMED OUT', 'DEADLINE_EXCEEDED')):
        return 504, True
    if any(
        token in detail
        for token in (
            'CONNECTION',
            'NETWORK',
            'TEMPORARY FAILURE',
            'NAME RESOLUTION',
            'REMOTE PROTOCOL',
        )
    ):
        return 502, True
    if isinstance(error, (TimeoutError, ConnectionError)):
        return 504 if isinstance(error, TimeoutError) else 502, True
    return 502, False


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    latency_ms: float
    prompt_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    parsed: Any = None
    raw_meta: dict[str, Any] = field(default_factory=dict)


class BaseProvider(ABC):
    name: str = 'base'

    @abstractmethod
    def generate_text(
        self,
        *,
        model: str,
        prompt: str,
        system_instruction: Optional[str] = None,
        temperature: float = 0.2,
        max_output_tokens: int = 4096,
    ) -> LLMResponse:
        raise NotImplementedError

    @abstractmethod
    def generate_structured(
        self,
        *,
        model: str,
        prompt: str,
        response_model: Type[BaseModel],
        system_instruction: Optional[str] = None,
        temperature: float = 0.2,
        max_output_tokens: int = 8192,
    ) -> LLMResponse:
        raise NotImplementedError

    def probe(self, model: str) -> dict[str, Any]:
        """Run a minimal real inference probe."""
        try:
            res = self.generate_text(
                model=model,
                prompt='Reply with exactly: OK',
                temperature=0.0,
                max_output_tokens=16,
            )
            return {
                'provider': self.name,
                'model': model,
                'status': 'ok',
                'latency_ms': res.latency_ms,
                'response_preview': res.text.strip()[:40],
                'prompt_tokens': res.prompt_tokens,
                'output_tokens': res.output_tokens,
                'error': None,
            }
        except ProviderError as exc:
            return {
                'provider': self.name,
                'model': model,
                'status': 'error',
                'latency_ms': None,
                'error': str(exc)[:240],
            }
