"""Wake local subscribers after commit. Database snapshots cover other processes."""
import asyncio
from contextlib import contextmanager
from threading import Lock

_lock = Lock()
_listeners = {}


@contextmanager
def subscribe(build_id):
    event = asyncio.Event()
    entry = (asyncio.get_running_loop(), event)
    with _lock:
        _listeners.setdefault(build_id, set()).add(entry)
    try:
        yield event
    finally:
        with _lock:
            _listeners[build_id].discard(entry)
            if not _listeners[build_id]:
                del _listeners[build_id]


def notify(build_id):
    with _lock:
        listeners = tuple(_listeners.get(build_id, ()))
    for loop, event in listeners:
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:
            pass  # Subscriber loop closed during disconnect.
