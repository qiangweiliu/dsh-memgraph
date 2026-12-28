"""L0: Domain-level exceptions independent of any storage or transport backend."""

from __future__ import annotations

from typing import Any


class MemGraphError(Exception):
    """Base error for all dsh-memgraph domain and application failures."""


class IsolationError(MemGraphError):
    """Raised when plugin-derived storage overlaps with read-only dsh raw memory."""


class ProvenanceError(MemGraphError):
    """Raised when a MemoryEvent lacks verifiable provenance pointers back to raw memory."""


class PortAdapterError(MemGraphError):
    """Raised by L3 infrastructure adapters wrapping storage, watcher, or model failures."""


class OperationCancelledError(MemGraphError):
    """Raised when an in-flight read, sync, or consolidation pipeline is interrupted gracefully."""

    def __init__(
        self,
        stage: str = "",
        reason: str = "cancelled",
        policy: str = "immediate_abort",
        partial_result: dict[str, Any] | None = None,
    ) -> None:
        self.stage = stage
        self.reason = reason or "cancelled"
        self.policy = policy
        self.partial_result = dict(partial_result) if partial_result is not None else None
        msg = f"Operation cancelled at stage '{stage or 'unknown'}' ({policy}): {self.reason}"
        super().__init__(msg)
