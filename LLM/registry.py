"""Declarative model & provider registry backed by LLM/models.json and env vars."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
import threading
import time
from typing import Any, Optional

from dotenv import load_dotenv

from .providers import (
    BaseProvider,
    GeminiProvider,
    OpenAICompatibleProvider,
    ProviderError,
    classify_provider_error,
)

LLM_ROOT = Path(__file__).resolve().parent
REPO_ROOT = LLM_ROOT.parent
MODELS_CONFIG_PATH = LLM_ROOT / 'models.json'
MODEL_CATALOG_TTL_SECONDS = 300

# Load backend/.env and repo .env if present (never override explicit process env).
for _env_file in (REPO_ROOT / '.env', REPO_ROOT / 'backend' / '.env', LLM_ROOT / '.env'):
    if _env_file.exists():
        load_dotenv(_env_file, override=False)

_PLACEHOLDER_KEYS = {
    '',
    'your_gemini_api_key_here',
    'your_api_key_here',
    'changeme',
}


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    display_name: str
    protocol: str
    api_key_env: tuple[str, ...]
    base_url_env: Optional[str] = None
    default_base_url: Optional[str] = None
    model_override_env: Optional[str] = None

    def resolve_api_key(self) -> str:
        for env_name in self.api_key_env:
            val = (os.getenv(env_name) or '').strip()
            if val and val.lower() not in _PLACEHOLDER_KEYS:
                return val
        return ''

    def resolve_base_url(self) -> str:
        if self.base_url_env:
            override = (os.getenv(self.base_url_env) or '').strip()
            if override:
                return override
        return self.default_base_url or ''

    @property
    def configured(self) -> bool:
        return bool(self.resolve_api_key())


@dataclass(frozen=True)
class ModelSpec:
    id: str
    provider: str
    model_name: str
    capabilities: tuple[str, ...]
    complexity: str = 'medium'
    cost_per_1m_input: float = 0.0
    cost_per_1m_output: float = 0.0
    context_window: int = 128000
    supports_structured_output: bool = True
    structured_output_mode: str = 'json_object'
    use_provider_override: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def blended_cost(self) -> float:
        return (self.cost_per_1m_input + 3.0 * self.cost_per_1m_output) / 4.0


class ModelRegistry:
    def __init__(self, config_path: Path = MODELS_CONFIG_PATH):
        self.config_path = config_path
        self.providers: dict[str, ProviderSpec] = {}
        self.models: list[ModelSpec] = []
        self._catalog_cache: dict[str, tuple[float, frozenset[str]]] = {}
        self._catalog_lock = threading.Lock()
        self.reload()

    def reload(self) -> None:
        self._catalog_cache.clear()
        raw = json.loads(self.config_path.read_text(encoding='utf-8'))
        self.providers = {
            name: ProviderSpec(
                name=name,
                display_name=cfg.get('display_name', name),
                protocol=cfg.get('protocol', 'openai_compatible'),
                api_key_env=tuple(cfg.get('api_key_env', ())),
                base_url_env=cfg.get('base_url_env'),
                default_base_url=cfg.get('default_base_url'),
                model_override_env=cfg.get('model_override_env'),
            )
            for name, cfg in raw.get('providers', {}).items()
        }
        models: list[ModelSpec] = []
        for item in raw.get('models', []):
            provider = self.providers.get(item['provider'])
            resolved_name = item['model_name']
            if item.get('use_provider_override') and provider and provider.model_override_env:
                env_model = (os.getenv(provider.model_override_env) or '').strip()
                if env_model:
                    resolved_name = env_model
            models.append(
                ModelSpec(
                    id=item['id'],
                    provider=item['provider'],
                    model_name=resolved_name,
                    capabilities=tuple(item.get('capabilities', ('general',))),
                    complexity=item.get('complexity', 'medium'),
                    cost_per_1m_input=float(item.get('cost_per_1m_input', 0.0)),
                    cost_per_1m_output=float(item.get('cost_per_1m_output', 0.0)),
                    context_window=int(item.get('context_window', 128000)),
                    supports_structured_output=bool(item.get('supports_structured_output', True)),
                    structured_output_mode=item.get(
                        'structured_output_mode',
                        'native_schema' if provider and provider.protocol == 'gemini' else 'json_object',
                    ),
                    use_provider_override=bool(item.get('use_provider_override', False)),
                )
            )
        gemini = next((m for m in models if m.id == 'gemini-primary'), None)
        if gemini:
            known_names = {m.model_name for m in models if m.provider == 'gemini'}
            for raw_name in os.getenv('GEMINI_FALLBACK_MODELS', '').split(','):
                name = raw_name.strip().removeprefix('models/')
                if name and name not in known_names:
                    models.append(replace(gemini, id=f'gemini:{name}', model_name=name,
                                          use_provider_override=False))
                    known_names.add(name)
        self.models = models

    def is_model_configured(self, spec: ModelSpec) -> bool:
        provider = self.providers.get(spec.provider)
        return bool(provider and provider.configured)

    def configured_models(self) -> list[ModelSpec]:
        return [m for m in self.models if self.is_model_configured(m)]

    def _provider_model_names(
        self,
        provider_name: str,
        *,
        force_refresh: bool = False,
    ) -> frozenset[str]:
        with self._catalog_lock:
            cached = self._catalog_cache.get(provider_name)
            if (
                cached
                and not force_refresh
                and time.monotonic() - cached[0] < MODEL_CATALOG_TTL_SECONDS
            ):
                return cached[1]

            try:
                model_names = frozenset(self.build_provider(provider_name).list_models())
            except ProviderError:
                raise
            except Exception as exc:  # noqa: BLE001
                status_code, retryable = classify_provider_error(exc)
                raise ProviderError(
                    f'Model catalogue request failed: {str(exc).splitlines()[0][:200]}',
                    provider=provider_name,
                    status_code=status_code,
                    retryable=retryable,
                ) from exc
            self._catalog_cache[provider_name] = (time.monotonic(), model_names)
            return model_names

    def verified_configured_models(self, *, force_refresh: bool = False) -> list[ModelSpec]:
        """Return configured model specs whose identifiers appear in a live provider catalogue."""
        configured = self.configured_models()
        if not configured:
            return []

        model_names_by_provider: dict[str, frozenset[str]] = {}
        failures: list[ProviderError] = []
        for provider_name in dict.fromkeys(model.provider for model in configured):
            try:
                model_names_by_provider[provider_name] = self._provider_model_names(
                    provider_name,
                    force_refresh=force_refresh,
                )
            except ProviderError as exc:
                failures.append(exc)

        verified = [
            model
            for model in configured
            if model.model_name in model_names_by_provider.get(model.provider, ())
        ]
        if not verified and failures:
            raise ProviderError(
                'No configured provider model catalogue could be verified.',
                status_code=503,
                retryable=True,
            ) from failures[0]
        return verified

    def build_provider(self, provider_name: str) -> BaseProvider:
        spec = self.providers.get(provider_name)
        if not spec or not spec.configured:
            raise ValueError(f'Provider "{provider_name}" is not configured.')
        api_key = spec.resolve_api_key()
        if spec.protocol == 'gemini':
            return GeminiProvider(api_key=api_key)
        return OpenAICompatibleProvider(
            provider_name=spec.name,
            api_key=api_key,
            base_url=spec.resolve_base_url(),
        )

    def status_summary(self) -> dict[str, Any]:
        return {
            'providers': [
                {
                    'name': p.name,
                    'display_name': p.display_name,
                    'protocol': p.protocol,
                    'configured': p.configured,
                    'env_vars': list(p.api_key_env),
                }
                for p in self.providers.values()
            ],
            'models': [
                {
                    'id': m.id,
                    'provider': m.provider,
                    'model_name': m.model_name,
                    'configured': self.is_model_configured(m),
                    'capabilities': list(m.capabilities),
                    'complexity': m.complexity,
                    'supports_structured_output': m.supports_structured_output,
                    'structured_output_mode': m.structured_output_mode,
                    'cost_per_1m_input': m.cost_per_1m_input,
                    'cost_per_1m_output': m.cost_per_1m_output,
                    'context_window': m.context_window,
                }
                for m in self.models
            ],
        }
