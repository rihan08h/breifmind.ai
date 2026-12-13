"""Native Google Gemini provider using google-genai."""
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


class GeminiProvider(BaseProvider):
    name = 'gemini'

    def __init__(self, api_key: str):
        self._api_key = api_key

    def _client(self, timeout_seconds: Optional[float] = None):
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise ProviderError(
                'google-genai SDK is not installed.',
                provider=self.name,
                status_code=503,
            ) from exc
        timeout_ms = int(max(0.1, timeout_seconds or 25.0) * 1000)
        return client_for(self.name, '', self._api_key, lambda: genai.Client(
            api_key=self._api_key,
            http_options=types.HttpOptions(
                timeout=timeout_ms,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        ))

    def list_models(self) -> list[str]:
        client = self._client()
        try:
            models = []
            for item in client.models.list():
                actions = [
                    str(action).lower()
                    for action in (getattr(item, 'supported_actions', None) or [])
                ]
                name = (getattr(item, 'name', '') or '').removeprefix('models/')
                if name and (not actions or 'generatecontent' in actions):
                    models.append(name)
            return sorted(set(models))
        except Exception as exc:  # noqa: BLE001
            status, retryable = classify_provider_error(exc)
            raise ProviderError(
                f'Model listing failed: {str(exc).splitlines()[0][:200]}',
                provider=self.name,
                status_code=status,
                retryable=retryable,
            ) from exc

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
        from google.genai import types

        client = self._client(timeout_seconds)
        started = time.perf_counter()
        try:
            config = types.GenerateContentConfig(
                http_options=types.HttpOptions(timeout=int(1000 * max(0.1, timeout_seconds or 25.0))),
                temperature=temperature,
                max_output_tokens=max_output_tokens,
                system_instruction=system_instruction,
            )
            response = client.models.generate_content(
                model=model,
                contents=prompt,
                config=config,
            )
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            usage = getattr(response, 'usage_metadata', None)
            return LLMResponse(
                text=(response.text or '').strip(),
                provider=self.name,
                model=model,
                latency_ms=latency_ms,
                prompt_tokens=getattr(usage, 'prompt_token_count', None),
                output_tokens=getattr(usage, 'candidates_token_count', None),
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
        structured_mode: str = 'native_schema',
    ) -> LLMResponse:
        from google.genai import types

        client = self._client(timeout_seconds)
        started = time.perf_counter()
        try:
            config = types.GenerateContentConfig(
                http_options=types.HttpOptions(timeout=int(1000 * max(0.1, timeout_seconds or 25.0))),
                temperature=temperature,
                max_output_tokens=max_output_tokens,
                response_mime_type='application/json',
                response_json_schema=json.loads(schema_text(response_model, native=True)),
                system_instruction=system_instruction,
            )
            response = client.models.generate_content(
                model=model,
                contents=prompt,
                config=config,
            )
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            usage = getattr(response, 'usage_metadata', None)
            parsed = getattr(response, 'parsed', None)
            text = (getattr(response, 'text', None) or '').strip()
            candidates = getattr(response, 'candidates', None) or []
            finish_reason = (
                str(getattr(candidates[0], 'finish_reason', '')).upper()
                if candidates
                else ''
            )
            if 'MAX_TOKEN' in finish_reason or 'MAX_OUTPUT' in finish_reason:
                raise StructuredOutputError(
                    error_details=[{'path': '$', 'type': 'response_truncated'}],
                    raw_output=text,
                    truncated=True,
                    provider=self.name,
                    model=model,
                )
            try:
                validated = self.parse_structured_response(
                    text,
                    response_model,
                    parsed=None if text else parsed,
                )
            except StructuredOutputError as exc:
                exc.provider = self.name
                exc.model = model
                raise
            return LLMResponse(
                text=text or validated.model_dump_json(),
                provider=self.name,
                model=model,
                latency_ms=latency_ms,
                prompt_tokens=getattr(usage, 'prompt_token_count', None),
                output_tokens=getattr(usage, 'candidates_token_count', None),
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
