"""OpenAI-compatible provider supporting Qwen (DashScope), DeepSeek, Mistral, and OpenAI."""
from __future__ import annotations

import json
import time
from typing import Optional, Type

from pydantic import BaseModel

from .base import BaseProvider, LLMResponse, ProviderError


def _classify_error(detail: str) -> tuple[int, bool]:
    upper = detail.upper()
    if '429' in upper or 'RATE' in upper:
        return 429, True
    if any(tok in upper for tok in ('500', '502', '503', '504', 'TIMEOUT', 'CONNECTION')):
        return 503, True
    return 502, False


class OpenAICompatibleProvider(BaseProvider):
    def __init__(self, *, provider_name: str, api_key: str, base_url: str):
        self.name = provider_name
        self._api_key = api_key
        self._base_url = base_url

    def _client(self):
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise ProviderError(
                'openai SDK is not installed.',
                provider=self.name,
                status_code=503,
            ) from exc
        return OpenAI(
            api_key=self._api_key,
            base_url=self._base_url,
            timeout=25.0,
            max_retries=0,
        )

    def _build_messages(self, prompt: str, system_instruction: Optional[str]) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = []
        if system_instruction:
            messages.append({'role': 'system', 'content': system_instruction})
        messages.append({'role': 'user', 'content': prompt})
        return messages

    def generate_text(
        self,
        *,
        model: str,
        prompt: str,
        system_instruction: Optional[str] = None,
        temperature: float = 0.2,
        max_output_tokens: int = 4096,
    ) -> LLMResponse:
        client = self._client()
        started = time.perf_counter()
        try:
            completion = client.chat.completions.create(
                model=model,
                messages=self._build_messages(prompt, system_instruction),
                temperature=temperature,
                max_tokens=max_output_tokens,
            )
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            text = (completion.choices[0].message.content or '').strip()
            usage = getattr(completion, 'usage', None)
            return LLMResponse(
                text=text,
                provider=self.name,
                model=model,
                latency_ms=latency_ms,
                prompt_tokens=getattr(usage, 'prompt_tokens', None),
                output_tokens=getattr(usage, 'completion_tokens', None),
            )
        except Exception as exc:  # noqa: BLE001
            detail = str(exc)
            status, retryable = _classify_error(detail)
            raise ProviderError(
                detail.splitlines()[0][:240],
                provider=self.name,
                model=model,
                status_code=status,
                retryable=retryable,
            ) from exc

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
        client = self._client()
        schema_json = json.dumps(response_model.model_json_schema(), ensure_ascii=False)
        guarded_system = (
            (system_instruction + '\n\n' if system_instruction else '')
            + 'Respond ONLY with valid JSON matching this JSON Schema:\n'
            + schema_json
        )
        started = time.perf_counter()
        try:
            completion = client.chat.completions.create(
                model=model,
                messages=self._build_messages(prompt, guarded_system),
                temperature=temperature,
                max_tokens=max_output_tokens,
                response_format={'type': 'json_object'},
            )
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            text = (completion.choices[0].message.content or '').strip()
            validated = response_model.model_validate_json(text)
            usage = getattr(completion, 'usage', None)
            return LLMResponse(
                text=text,
                provider=self.name,
                model=model,
                latency_ms=latency_ms,
                prompt_tokens=getattr(usage, 'prompt_tokens', None),
                output_tokens=getattr(usage, 'completion_tokens', None),
                parsed=validated,
            )
        except Exception as exc:  # noqa: BLE001
            detail = str(exc)
            status, retryable = _classify_error(detail)
            raise ProviderError(
                detail.splitlines()[0][:240],
                provider=self.name,
                model=model,
                status_code=status,
                retryable=retryable,
            ) from exc

    def list_models(self) -> list[str]:
        client = self._client()
        try:
            items = client.models.list()
            return sorted(getattr(m, 'id', '') for m in items.data if getattr(m, 'id', ''))
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(
                f'Model listing failed: {str(exc)[:200]}',
                provider=self.name,
                status_code=502,
            ) from exc
