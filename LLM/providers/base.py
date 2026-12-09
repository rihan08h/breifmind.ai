"""Base abstractions for BriefMind LLM providers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import json
import re
from typing import Any, Optional, Type

from pydantic import BaseModel, ValidationError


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


class StructuredOutputError(ProviderError):
    """A model responded, but its output did not satisfy the requested schema."""

    def __init__(
        self,
        *,
        error_details: list[dict[str, str]],
        raw_output: str = '',
        truncated: bool = False,
        provider: str = '',
        model: str = '',
        provider_failure: str = '',
        status_code: int = 422,
    ):
        self.error_details = error_details[:8]
        self.raw_output = raw_output
        self.truncated = truncated
        summary = '; '.join(
            f'{item["path"]} ({item["type"]})' for item in self.error_details
        ) or '$ (invalid_structured_output)'
        if truncated:
            summary = f'$ (response_truncated); {summary}'
        if provider_failure:
            summary += f'; provider fallback failed ({provider_failure})'
        super().__init__(
            f'Structured response validation failed: {summary}.',
            provider=provider,
            model=model,
            status_code=status_code,
            retryable=False,
        )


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
        timeout_seconds: Optional[float] = None,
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
        timeout_seconds: Optional[float] = None,
        structured_mode: str = 'json_object',
    ) -> LLMResponse:
        raise NotImplementedError

    @staticmethod
    def parse_structured_response(
        text: str,
        response_model: Type[BaseModel],
        *,
        parsed: Any = None,
    ) -> BaseModel:
        """Parse conservative JSON formatting variants and preserve safe schema diagnostics."""
        raw_output = text or ''
        value = parsed
        if not raw_output and parsed is not None:
            try:
                raw_output = json.dumps(
                    parsed.model_dump() if isinstance(parsed, BaseModel) else parsed,
                    ensure_ascii=False,
                )
            except (TypeError, ValueError):
                raw_output = ''
        if value is None:
            candidate = raw_output.strip().lstrip('\ufeff').strip()
            if candidate.startswith('```') and candidate.endswith('```'):
                first_newline = candidate.find('\n')
                if first_newline < 0:
                    candidate = ''
                else:
                    fence_label = candidate[3:first_newline].strip().lower()
                    if fence_label not in ('', 'json'):
                        candidate = ''
                    else:
                        candidate = candidate[first_newline + 1:-3].strip()
            def reject_constant(_value: str) -> None:
                raise ValueError('Non-standard JSON constant.')

            def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
                result: dict[str, Any] = {}
                for key, item in pairs:
                    if key in result:
                        raise ValueError('Duplicate JSON object key.')
                    result[key] = item
                return result

            try:
                value = json.loads(
                    candidate,
                    parse_constant=reject_constant,
                    object_pairs_hook=reject_duplicate_keys,
                )
            except (json.JSONDecodeError, TypeError, ValueError):
                raise StructuredOutputError(
                    error_details=[{'path': '$', 'type': 'json_invalid'}],
                    raw_output=raw_output,
                ) from None

        try:
            return response_model.model_validate(value)
        except ValidationError as exc:
            details = []
            for error in exc.errors(include_input=False, include_url=False)[:8]:
                error_type = str(error.get('type', 'validation_error'))
                location = error.get('loc', ())
                if error_type == 'extra_forbidden':
                    parent_path = '.'.join(str(part) for part in location[:-1])
                    path = f'{parent_path}.<extra>' if parent_path else '$'
                else:
                    path = '.'.join(str(part) for part in location) or '$'
                details.append({'path': path, 'type': error_type})
            raise StructuredOutputError(
                error_details=details,
                raw_output=raw_output,
            ) from None

    @staticmethod
    def openai_json_schema(response_model: Type[BaseModel]) -> dict[str, Any]:
        """Adapt Pydantic's schema to the strict subset used by OpenAI JSON-schema mode."""
        schema = response_model.model_json_schema()

        def adapt(node: Any) -> None:
            if isinstance(node, dict):
                node.pop('default', None)
                if node.get('type') == 'object':
                    properties = node.get('properties', {})
                    node['additionalProperties'] = False
                    node['required'] = list(properties)
                for child in node.values():
                    adapt(child)
            elif isinstance(node, list):
                for child in node:
                    adapt(child)

        adapt(schema)
        return schema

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
