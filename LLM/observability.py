"""LangSmith observability helper (activates automatically when API key is configured)."""
from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from typing import Any, Iterator


def langsmith_status() -> dict[str, Any]:
    api_key = (os.getenv('LANGSMITH_API_KEY') or os.getenv('LANGCHAIN_API_KEY') or '').strip()
    tracing_flag = (
        os.getenv('LANGSMITH_TRACING')
        or os.getenv('LANGCHAIN_TRACING_V2')
        or ''
    ).strip().lower()
    sdk_installed = False
    try:
        import langsmith  # noqa: F401
        sdk_installed = True
    except ImportError:
        pass
    return {
        'sdk_installed': sdk_installed,
        'api_key_configured': bool(api_key),
        'tracing_enabled': bool(api_key) and tracing_flag in ('true', '1', 'yes'),
        'project': os.getenv('LANGSMITH_PROJECT') or os.getenv('LANGCHAIN_PROJECT') or 'briefmind-ai',
    }


@contextmanager
def trace_llm_call(
    name: str,
    *,
    metadata: dict[str, Any] | None = None,
    inputs: dict[str, Any] | None = None,
) -> Iterator[dict[str, Any]]:
    """Wrap an LLM call in a LangSmith trace context when tracing is enabled."""
    status = langsmith_status()
    trace_bag: dict[str, Any] = {'traced': False, 'metadata': metadata or {}}
    trace_cm = None
    if status['sdk_installed'] and status['tracing_enabled']:
        try:
            from langsmith import trace

            trace_cm = trace(
                name=name,
                run_type='llm',
                inputs=inputs or {},
                metadata=metadata or {},
            )
            run = trace_cm.__enter__()
            trace_bag['traced'] = True
            trace_bag['run'] = run
        except Exception:
            trace_cm = None
            trace_bag['traced'] = False

    if trace_cm is None:
        yield trace_bag
        return

    exc_info: tuple[Any, Any, Any] = (None, None, None)
    try:
        yield trace_bag
    except BaseException:
        exc_info = sys.exc_info()
        raise
    finally:
        try:
            trace_cm.__exit__(*exc_info)
        except Exception:
            # Never mask the caller's exception or break LLM failover due to telemetry failures.
            pass
