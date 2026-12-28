"""L5A: Lightweight thread-safe in-process EventBus decoupling L1 Delta producers from L2A consumers."""

from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any, Callable, TypeVar

T = TypeVar("T")
Handler = Callable[[Any], None]


class EventBus:
    """Synchronous serialized in-process pub/sub bus ensuring thread-safe Delta delivery."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._subscribers: dict[type[Any], list[Handler]] = defaultdict(list)

    def subscribe(self, event_type: type[T], handler: Callable[[T], None]) -> None:
        with self._lock:
            self._subscribers[event_type].append(handler)

    def publish(self, event: Any) -> None:
        with self._lock:
            handlers = list(self._subscribers.get(type(event), []))
            for handler in handlers:
                handler(event)
