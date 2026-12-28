"""L0: Pure-Python thread-safe cooperative CancellationToken with critical-section shielding."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Iterator

from dsh_memgraph.domain.exceptions import OperationCancelledError


class CancellationToken:
    """Cooperative cancellation primitive shared across L1/L2/L4/L5 without external dependencies.

    Supports:
    - Immediate cancellation checks (`raise_if_cancelled`) for read-only & pre-commit stages.
    - Interruptible waits (`wait_or_cancel`) so pacing/backoff sleeps exit immediately on abort.
    - Critical-section shielding (`shield()`) so atomic SQLite commits finish cleanly before
      propagating cancellation at the next safe boundary.
    """

    def __init__(self, *, parent: "CancellationToken | None" = None) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._reason: str = ""
        self._shield_depth: int = 0
        self._parent = parent

    def cancel(self, reason: str = "cancelled") -> None:
        with self._lock:
            if not self._event.is_set():
                self._reason = reason or "cancelled"
                self._event.set()

    @property
    def is_cancelled(self) -> bool:
        if self._event.is_set():
            return True
        if self._parent is not None and self._parent.is_cancelled:
            return True
        return False

    @property
    def is_shielded(self) -> bool:
        with self._lock:
            return self._shield_depth > 0

    @property
    def reason(self) -> str:
        with self._lock:
            if self._reason:
                return self._reason
        if self._parent is not None and self._parent.is_cancelled:
            return self._parent.reason
        return "cancelled"

    @contextmanager
    def shield(self) -> Iterator[None]:
        """Defer cooperative cancellation raises while inside an atomic commit critical section."""
        with self._lock:
            self._shield_depth += 1
        try:
            yield
        finally:
            with self._lock:
                self._shield_depth = max(0, self._shield_depth - 1)

    def raise_if_cancelled(
        self,
        stage: str = "",
        *,
        policy: str = "immediate_abort",
        partial_result: dict[str, Any] | None = None,
        respect_shield: bool = True,
    ) -> None:
        """Raise OperationCancelledError if cancelled (unless currently inside a shielded block)."""
        if respect_shield and self.is_shielded:
            return
        if self.is_cancelled:
            raise OperationCancelledError(
                stage=stage,
                reason=self.reason,
                policy=policy,
                partial_result=partial_result,
            )

    def wait_or_cancel(self, timeout_seconds: float) -> bool:
        """Sleep up to `timeout_seconds`, waking immediately if cancelled. Returns True if cancelled."""
        if timeout_seconds <= 0:
            return self.is_cancelled
        if self.is_cancelled:
            return True
        if self._parent is None:
            return self._event.wait(timeout=timeout_seconds)
        # Poll briefly when chained to a parent token so either triggers early wakeup
        remaining = timeout_seconds
        step = min(0.02, timeout_seconds)
        while remaining > 0:
            if self.is_cancelled:
                return True
            if self._event.wait(timeout=min(step, remaining)):
                return True
            remaining -= step
        return self.is_cancelled


class _NeverCancelledToken(CancellationToken):
    """Zero-overhead immutable null token used when callers do not supply cancellation."""

    def cancel(self, reason: str = "cancelled") -> None:
        return None

    @property
    def is_cancelled(self) -> bool:
        return False


NEVER_CANCELLED: CancellationToken = _NeverCancelledToken()
