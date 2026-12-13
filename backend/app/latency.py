"""Request-local aggregate durations, counters, and request-correlated logs.
Never records prompts, credentials, workspace contents, or PII.
"""
from __future__ import annotations

from contextvars import ContextVar
import logging
import re
from time import perf_counter
from uuid import uuid4

logger = logging.getLogger('briefmind.latency')

_current = ContextVar('request_durations', default=None)
_counters = ContextVar('request_counters', default=None)
_request_id = ContextVar('request_id', default='')
_SAFE_REQ_ID = re.compile(r'^[a-zA-Z0-9._-]{4,64}$')


def current_request_id() -> str:
    return _request_id.get() or ''


def record(name: str, start: float) -> None:
    timings = _current.get()
    if timings is not None:
        timings[name] = timings.get(name, 0.0) + (perf_counter() - start) * 1000.0


def increment(name: str, amount: int = 1) -> None:
    counts = _counters.get()
    if counts is not None:
        counts[name] = counts.get(name, 0) + amount


def snapshot() -> dict:
    return {
        'request_id': current_request_id(),
        'timings_ms': {k: round(v, 2) for k, v in (_current.get() or {}).items()},
        'counters': dict(_counters.get() or {}),
    }


class TimingMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not scope['path'].startswith('/api/'):
            return await self.app(scope, receive, send)

        raw_headers = dict(scope.get('headers') or ())
        incoming_id = raw_headers.get(b'x-request-id', b'').decode('ascii', errors='ignore').strip()
        req_id = incoming_id if _SAFE_REQ_ID.fullmatch(incoming_id) else uuid4().hex[:12]

        start = perf_counter()
        timings: dict[str, float] = {}
        counts: dict[str, int] = {}
        status_code = 0

        t_token = _current.set(timings)
        c_token = _counters.set(counts)
        r_token = _request_id.set(req_id)

        async def timed(message):
            nonlocal status_code
            if message['type'] == 'http.response.start':
                status_code = int(message.get('status') or 0)
                timings['headers'] = (perf_counter() - start) * 1000.0
                values = ', '.join(f'{key};dur={value:.2f}' for key, value in timings.items())
                headers = message.setdefault('headers', [])
                headers.append((b'server-timing', values.encode('ascii')))
                headers.append((b'x-request-id', req_id.encode('ascii')))
            await send(message)

        try:
            await self.app(scope, receive, timed)
        finally:
            total_ms = round((perf_counter() - start) * 1000.0, 2)
            stages = ' '.join(f'{k}={v:.1f}ms' for k, v in timings.items())
            c_str = ' '.join(f'{k}={v}' for k, v in counts.items())
            logger.info(
                'request_id=%s method=%s path=%s status=%s total_ms=%.2f%s%s',
                req_id,
                scope.get('method', ''),
                scope.get('path', ''),
                status_code,
                total_ms,
                f' stages=[{stages}]' if stages else '',
                f' counters=[{c_str}]' if c_str else '',
            )
            _current.reset(t_token)
            _counters.reset(c_token)
            _request_id.reset(r_token)
