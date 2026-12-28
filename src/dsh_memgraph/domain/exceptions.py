"""L0: Domain-level exceptions independent of any storage or transport backend."""

from __future__ import annotations


class MemGraphError(Exception):
    """Base error for all dsh-memgraph domain and application failures."""


class IsolationError(MemGraphError):
    """Raised when plugin-derived storage overlaps with read-only dsh raw memory."""


class ProvenanceError(MemGraphError):
    """Raised when a MemoryEvent lacks verifiable provenance pointers back to raw memory."""


class PortAdapterError(MemGraphError):
    """Raised by L3 infrastructure adapters wrapping storage, watcher, or model failures."""
