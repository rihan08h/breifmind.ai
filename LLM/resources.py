"""Process-local synchronous transports and immutable schema encodings only."""
from __future__ import annotations

import atexit
from functools import lru_cache
import hashlib
import json
from threading import Lock
from weakref import WeakSet

from .providers.base import BaseProvider

_lock = Lock()
_clients = {}
_live = WeakSet()


def client_for(provider, url, key, factory):
    # Rotation drops the old strong reference. In-flight calls own their own
    # references until completion. Never close a transport underneath them.
    identity = (url, hashlib.sha256(key.encode()).digest())
    with _lock:
        current = _clients.get(provider)
        if current is None or current[0] != identity:
            client = factory()
            _live.add(client)
            _clients[provider] = (identity, client)
        return _clients[provider][1]


@lru_cache(maxsize=64)
def schema_text(model, native=False):
    schema = model.model_json_schema() if native else BaseProvider.openai_json_schema(model)
    return json.dumps(schema, ensure_ascii=False, separators=(',', ':'))


def shutdown():
    with _lock:
        live = list(_live)
        _clients.clear()
        _live.clear()
    for client in live:
        try:
            client.close()
        except Exception:
            pass
    schema_text.cache_clear()


atexit.register(shutdown)
