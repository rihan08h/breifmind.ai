"""Base abstractions for BriefMind LLM providers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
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
