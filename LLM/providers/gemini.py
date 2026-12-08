"""Native Google Gemini provider using google-genai."""
from __future__ import annotations

import time
from typing import Optional, Type

from pydantic import BaseModel

from .base import BaseProvider, LLMResponse, ProviderError, classify_provider_error


class GeminiProvider(BaseProvider):
    name = 'gemini'

    def __init__(self, api_key: str):
        self._api_key = api_key

    def _client(self):
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise ProviderError(
                'google-genai SDK is not installed.',
                provider=self.name,
                status_code=503,
            ) from exc
        return genai.Client(api_key=self._api_key, http_options=types.HttpOptions(timeout=25_000))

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
    ) -> LLMResponse:
        from google.genai import types

        client = self._client()
        started = time.perf_counter()
        try:
            config = types.GenerateContentConfig(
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
    ) -> LLMResponse:
        from google.genai import types

        client = self._client()
        started = time.perf_counter()
        try:
            config = types.GenerateContentConfig(
                temperature=temperature,
                max_output_tokens=max_output_tokens,
                response_mime_type='application/json',
                response_schema=response_model,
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
            if isinstance(parsed, response_model):
                validated = parsed
            elif parsed is not None:
                validated = response_model.model_validate(parsed)
            elif text:
                validated = response_model.model_validate_json(text)
            else:
                raise ProviderError(
                    'Empty structured response from Gemini.',
                    provider=self.name,
                    model=model,
                    retryable=True,
                )
            return LLMResponse(
                text=text or validated.model_dump_json(),
                provider=self.name,
                model=model,
                latency_ms=latency_ms,
                prompt_tokens=getattr(usage, 'prompt_token_count', None),
                output_tokens=getattr(usage, 'candidates_token_count', None),
                parsed=validated,
            )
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
