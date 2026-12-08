from __future__ import annotations

import os
import time
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel

BACKEND_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_ROOT / '.env', override=False)

DEFAULT_MODEL = 'gemini-3.5-flash-lite'
MODEL_DISCOVERY_TTL_SECONDS = 600
FAILED_MODEL_COOLDOWN_SECONDS = 600
MAX_DISCOVERED_FALLBACKS = 8
MAX_STRUCTURED_MODEL_CANDIDATES = 3
_ACTIVE_MODEL: str | None = None
_FAILED_MODELS: dict[str, float] = {}
_DISCOVERY_CACHE: dict[str, Any] = {'checked_at': 0.0, 'models': []}


class AIServiceError(RuntimeError):
    """Raised when a Gemini or agentic AI call cannot be completed."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def get_gemini_api_key() -> str:
    return (
        os.getenv('GEMINI_API_KEY')
        or os.getenv('LLM_API_KEY')
        or ''
    ).strip()


def require_gemini_api_key() -> str:
    api_key = get_gemini_api_key()
    if not api_key or api_key == 'your_gemini_api_key_here':
        raise AIServiceError(
            'Gemini is not configured. Set GEMINI_API_KEY in backend/.env and restart the backend.',
            status_code=503,
        )
    return api_key


def get_primary_model() -> str:
    return (
        os.getenv('GEMINI_MODEL')
        or os.getenv('LLM_MODEL')
        or DEFAULT_MODEL
    ).strip()


def record_working_model(model_name: str | None) -> None:
    global _ACTIVE_MODEL
    clean = (model_name or '').strip()
    if clean:
        _ACTIVE_MODEL = clean
        _FAILED_MODELS.pop(clean, None)


def clear_failing_active_model(model_name: str | None) -> None:
    global _ACTIVE_MODEL
    clean = (model_name or '').strip()
    if clean:
        _FAILED_MODELS[clean] = time.time() + FAILED_MODEL_COOLDOWN_SECONDS
    if _ACTIVE_MODEL and clean and _ACTIVE_MODEL == clean:
        _ACTIVE_MODEL = None


def configured_fallback_models() -> list[str]:
    """Fallback models from GEMINI_FALLBACK_MODELS (comma separated), if provided."""
    raw = os.getenv('GEMINI_FALLBACK_MODELS', '')
    return [item.strip() for item in raw.split(',') if item.strip()]


def discover_available_models(force: bool = False) -> list[dict[str, Any]]:
    """List models the configured key can actually call (generateContent), cached."""
    age = time.time() - _DISCOVERY_CACHE['checked_at']
    if not force and _DISCOVERY_CACHE['models'] and age < MODEL_DISCOVERY_TTL_SECONDS:
        return _DISCOVERY_CACHE['models']

    api_key = require_gemini_api_key()
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise AIServiceError('The Gemini SDK is missing.', status_code=503) from exc

    try:
        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=15_000))
        discovered: list[dict[str, Any]] = []
        for model in client.models.list():
            actions = [a.lower() for a in (getattr(model, 'supported_actions', None) or [])]
            if actions and 'generatecontent' not in actions:
                continue
            name = (getattr(model, 'name', '') or '').removeprefix('models/')
            if not name.startswith('gemini'):
                continue
            discovered.append({
                'name': name,
                'display_name': getattr(model, 'display_name', None) or name,
                'input_token_limit': getattr(model, 'input_token_limit', None),
                'output_token_limit': getattr(model, 'output_token_limit', None),
            })
    except Exception as exc:  # noqa: BLE001
        raise AIServiceError(f'Model discovery failed: {str(exc)[:200]}', status_code=502) from exc

    _DISCOVERY_CACHE['checked_at'] = time.time()
    _DISCOVERY_CACHE['models'] = discovered
    return discovered


_NON_CHAT_TOKENS = (
    'image', 'tts', 'live', 'audio', 'embedding', 'imagen', 'veo', 'aqa',
    'robotics', 'computer-use', 'nano-banana', 'omni', '2.5-',
)


def _model_priority(name: str) -> tuple[int, str]:
    low = name.lower()
    if '3.5-flash-lite' in low:
        return (0, name)
    if 'flash-lite' in low:
        return (1, name)
    if '3.5-flash' in low or '3.6-flash' in low or '3.7-flash' in low:
        return (2, name)
    if 'flash' in low:
        return (3, name)
    return (4, name)


def _discovered_fallbacks(*, auto_discover: bool = False) -> list[str]:
    """Prefer fast, reliable flash-lite / flash chat models from the live catalogue."""
    models = _DISCOVERY_CACHE.get('models') or []
    if not models and auto_discover and get_gemini_api_key():
        try:
            models = discover_available_models(force=False)
        except AIServiceError:
            models = []
    names = [
        item['name']
        for item in models
        if not any(tok in item['name'].lower() for tok in _NON_CHAT_TOKENS)
    ]
    names.sort(key=_model_priority)
    return names[:MAX_DISCOVERED_FALLBACKS]


def candidate_models(
    preferred_model: str | None = None,
    *,
    auto_discover: bool = False,
) -> list[str]:
    now = time.time()
    ordered: list[str] = []
    fallbacks = configured_fallback_models() or _discovered_fallbacks(auto_discover=auto_discover)
    raw_chain = (_ACTIVE_MODEL, preferred_model, get_primary_model(), *fallbacks)
    for model in raw_chain:
        clean = (model or '').strip()
        if not clean or clean in ordered:
            continue
        cooldown_until = _FAILED_MODELS.get(clean, 0.0)
        if cooldown_until > now:
            continue
        ordered.append(clean)
    # If every candidate was in cooldown, fall back to full list without cooldown filter
    if not ordered:
        for model in raw_chain:
            clean = (model or '').strip()
            if clean and clean not in ordered:
                ordered.append(clean)
    return ordered


def is_rate_limit_error(err_str: str) -> bool:
    upper = err_str.upper()
    return '429' in upper or 'RESOURCE_EXHAUSTED' in upper


def is_transient_unavailable_error(err_str: str) -> bool:
    upper = err_str.upper()
    return any(
        token in upper
        for token in (
            '503',
            '504',
            'UNAVAILABLE',
            'HIGH DEMAND',
            'OVERLOADED',
            'TEMPORARILY UNAVAILABLE',
            'DEADLINE_EXCEEDED',
            'TIMEOUT',
            'TIMED OUT',
        )
    )


def is_model_unavailable_error(err_str: str) -> bool:
    upper = err_str.upper()
    return any(
        token in upper
        for token in ('404', 'NOT_FOUND', '403', 'PERMISSION_DENIED')
    )


def generate_structured_with_fallback(
    prompt: str,
    response_model: type[BaseModel],
    *,
    temperature: float = 0.2,
    max_output_tokens: int = 8192,
    max_retries: int = 2,
) -> BaseModel:
    """Invoke Gemini structured output with automatic retry and model fallback."""
    api_key = require_gemini_api_key()

    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise AIServiceError(
            'The Gemini SDK is missing. Install backend requirements to enable AI discovery.',
            status_code=503,
        ) from exc

    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=25_000))
    models = candidate_models(auto_discover=True)
    if models:
        models = [
            models[0],
            *sorted(models[1:], key=_model_priority)[
                : MAX_STRUCTURED_MODEL_CANDIDATES - 1
            ],
        ]
    last_error: Exception | None = None

    for model_name in models:
        for attempt in range(max_retries + 1):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type='application/json',
                        response_schema=response_model,
                        temperature=temperature,
                        max_output_tokens=max_output_tokens,
                    ),
                )
                parsed = getattr(response, 'parsed', None)
                if isinstance(parsed, response_model):
                    record_working_model(model_name)
                    return parsed
                if parsed is not None:
                    record_working_model(model_name)
                    return response_model.model_validate(parsed)
                text = getattr(response, 'text', None)
                if not text:
                    raise ValueError('Gemini returned an empty response.')
                record_working_model(model_name)
                return response_model.model_validate_json(text)
            except AIServiceError:
                raise
            except Exception as exc:
                last_error = exc
                err_str = str(exc)
                if is_rate_limit_error(err_str):
                    if attempt < max_retries:
                        time.sleep(min(4, 2 ** attempt))
                        continue
                    break
                if is_transient_unavailable_error(err_str):
                    if attempt < 1:
                        time.sleep(1.5)
                        continue
                    break
                if is_model_unavailable_error(err_str):
                    break
                break

    detail = str(last_error)[:300] if last_error else 'Unknown Gemini failure'
    status = 429 if is_rate_limit_error(detail) else 503 if is_transient_unavailable_error(detail) else 502
    raise AIServiceError(f'Gemini AI request failed across fallback models: {detail}', status_code=status)


def create_chat_model(
    model_name: str | None = None,
    *,
    temperature: float = 0.2,
    timeout: int = 90,
) -> Any:
    """Create a LangChain ChatGoogleGenerativeAI instance for LangGraph agents."""
    api_key = require_gemini_api_key()
    try:
        from langchain_google_genai import ChatGoogleGenerativeAI
    except ImportError as exc:
        raise AIServiceError(
            'The agent SDK is missing. Install backend requirements to enable Agentic AI.',
            status_code=503,
        ) from exc

    return ChatGoogleGenerativeAI(
        model=(model_name or _ACTIVE_MODEL or get_primary_model()),
        temperature=temperature,
        google_api_key=api_key,
        max_retries=0,
        timeout=timeout,
    )


def _module_available(name: str) -> bool:
    try:
        return find_spec(name) is not None
    except Exception:
        return False


def get_ai_runtime_status() -> dict[str, Any]:
    """Return fast local readiness metadata for Gemini, LangGraph, and MCP."""
    api_key = get_gemini_api_key()
    configured = bool(api_key and api_key != 'your_gemini_api_key_here')
    genai_ready = _module_available('google.genai')
    agent_sdk_ready = all(
        _module_available(mod)
        for mod in ('langchain_google_genai', 'langgraph', 'langchain_mcp_adapters', 'mcp')
    )
    return {
        'gemini_configured': configured,
        'primary_model': _ACTIVE_MODEL or get_primary_model(),
        'fallback_models': candidate_models(),
        'fallback_source': 'env' if configured_fallback_models() else (
            'discovered' if _DISCOVERY_CACHE.get('models') else 'none'
        ),
        'genai_sdk_ready': genai_ready,
        'agent_sdk_ready': agent_sdk_ready,
    }


def probe_model_inference(model_name: str) -> dict[str, Any]:
    """Make one tiny real generate_content call and report latency / status."""
    api_key = require_gemini_api_key()
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise AIServiceError('The Gemini SDK is missing.', status_code=503) from exc

    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=20_000))
    started = time.perf_counter()
    try:
        response = client.models.generate_content(
            model=model_name,
            contents='Reply with exactly: OK',
            config=types.GenerateContentConfig(temperature=0, max_output_tokens=16),
        )
        latency = round((time.perf_counter() - started) * 1000, 1)
        usage = getattr(response, 'usage_metadata', None)
        record_working_model(model_name)
        return {
            'model': model_name,
            'status': 'ok',
            'latency_ms': latency,
            'response_preview': (response.text or '').strip()[:40],
            'prompt_tokens': getattr(usage, 'prompt_token_count', None),
            'output_tokens': getattr(usage, 'candidates_token_count', None),
            'error': None,
        }
    except Exception as exc:  # noqa: BLE001
        detail = str(exc)
        status = (
            'rate_limited' if is_rate_limit_error(detail)
            else 'unavailable' if is_model_unavailable_error(detail)
            else 'error'
        )
        return {
            'model': model_name,
            'status': status,
            'latency_ms': round((time.perf_counter() - started) * 1000, 1),
            'error': detail.splitlines()[0][:240],
        }
