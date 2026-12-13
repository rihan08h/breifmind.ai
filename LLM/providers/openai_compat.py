"""OpenAI-compatible provider supporting Qwen (DashScope), DeepSeek, Mistral, and OpenAI."""
from __future__ import annotations

import json
import time
from ..resources import client_for, schema_text
from typing import Optional, Type

from pydantic import BaseModel

from .base import (
    BaseProvider,
    LLMResponse,
    ProviderError,
    StructuredOutputError,
    classify_provider_error,
)


class OpenAICompatibleProvider(BaseProvider):
    def __init__(self, *, provider_name: str, api_key: str, base_url: str):
        self.name = provider_name
        self._api_key = api_key
        self._base_url = base_url

    def _client(self, timeout_seconds: Optional[float] = None):
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise ProviderError(
                'openai SDK is not installed.',
                provider=self.name,
                status_code=503,
            ) from exc
        return client_for(self.name, self._base_url, self._api_key, lambda: OpenAI(
            api_key=self._api_key,
            base_url=self._base_url,
            timeout=25.0,
            max_retries=0,
        ))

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
        timeout_seconds: Optional[float] = None,
    ) -> LLMResponse:
        client = self._client(timeout_seconds)
        started = time.perf_counter()
        try:
            completion = client.chat.completions.create(
                model=model,
                messages=self._build_messages(prompt, system_instruction),
                temperature=temperature,
                max_tokens=max_output_tokens,
                timeout=max(0.1, timeout_seconds or 25.0),
                **({'reasoning_effort': 'low'} if self.name == 'groq' and model.startswith('openai/gpt-oss-') else {}),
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
            status, retryable = classify_provider_error(exc)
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
        timeout_seconds: Optional[float] = None,
        structured_mode: str = 'json_object',
    ) -> LLMResponse:
        client = self._client(timeout_seconds)
        schema_json = schema_text(response_model)
        guarded_system = (
            (system_instruction + '\n\n' if system_instruction else '')
            + 'Respond ONLY with valid JSON matching this JSON Schema:\n'
            + schema_json
        )
        started = time.perf_counter()
        try:
            request_options = {}
            if structured_mode == 'json_schema':
                request_options['response_format'] = {
                    'type': 'json_schema',
                    'json_schema': {
                        'name': response_model.__name__.lower(),
                        'strict': True,
                        'schema': json.loads(schema_json),
                    },
                }
            else:
                request_options['response_format'] = {'type': 'json_object'}
            completion = client.chat.completions.create(
                model=model,
                messages=self._build_messages(prompt, guarded_system),
                temperature=temperature,
                max_tokens=max_output_tokens,
                timeout=max(0.1, timeout_seconds or 25.0),
                **({'reasoning_effort': 'low'} if self.name == 'groq' and model.startswith('openai/gpt-oss-') else {}),
                **request_options,
            )
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            choice = completion.choices[0]
            text = (choice.message.content or '').strip()
            finish_reason = str(getattr(choice, 'finish_reason', '') or '').lower()
            if finish_reason in {'length', 'max_tokens', 'max_output_tokens'}:
                raise StructuredOutputError(
                    error_details=[{'path': '$', 'type': 'response_truncated'}],
                    raw_output=text,
                    truncated=True,
                    provider=self.name,
                    model=model,
                )
            try:
                validated = self.parse_structured_response(text, response_model)
            except StructuredOutputError as exc:
                exc.provider = self.name
                exc.model = model
                raise
            usage = getattr(completion, 'usage', None)
            return LLMResponse(
                text=text,
                provider=self.name,
                model=model,
                latency_ms=latency_ms,
                prompt_tokens=getattr(usage, 'prompt_tokens', None),
                output_tokens=getattr(usage, 'completion_tokens', None),
                parsed=validated,
                raw_meta={'finish_reason': finish_reason} if finish_reason else {},
            )
        except StructuredOutputError:
            raise
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            detail = str(exc)
            status, retryable = classify_provider_error(exc)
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
            if self.name == 'groq':
                client = client.with_options(timeout=2.0, max_retries=0)
            items = client.models.list()
            return sorted(m.id for m in items.data if getattr(m, 'id', '')
                          and getattr(m, 'active', True) is not False)
        except Exception as exc:  # noqa: BLE001
            status, retryable = classify_provider_error(exc)
            raise ProviderError(
                f'Model listing failed: {str(exc)[:200]}',
                provider=self.name,
                status_code=status,
                retryable=retryable,
            ) from exc
