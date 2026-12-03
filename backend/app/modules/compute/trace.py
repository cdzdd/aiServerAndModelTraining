"""Live listeners only. No trace is written to a job or retained after a stream closes."""

from collections.abc import Callable
from contextlib import contextmanager
from threading import Lock
from uuid import UUID

_listeners: dict[UUID, Callable[[dict], None]] = {}
_lock = Lock()


@contextmanager
def watch_trace(assistant_message_id: UUID, send: Callable[[dict], None]):
    with _lock:
        _listeners[assistant_message_id] = send
    try:
        yield
    finally:
        with _lock:
            if _listeners.get(assistant_message_id) is send:
                del _listeners[assistant_message_id]


def trace_watched(assistant_message_id: UUID) -> bool:
    with _lock:
        return assistant_message_id in _listeners


def publish_trace(assistant_message_id: UUID, point: dict) -> None:
    with _lock:
        send = _listeners.get(assistant_message_id)
    if send is not None:
        send(point)
