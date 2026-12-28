"""L0: Standardized Delta events flowing from L1 (Ingestion) -> L2 (Graph) and L2C reports."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

from dsh_memgraph.domain.models import DaySummary, DirectoryNode


class DirectoryChangeKind(str, Enum):
    CREATED = "created"
    DELETED = "deleted"
    MOVED = "moved"
    MODIFIED = "modified"
    PROJECT_CHANGED = "project_changed"


@dataclass(frozen=True)
class DirectoryDeltaItem:
    """Single coalesced filesystem topology change."""

    kind: DirectoryChangeKind
    path: str
    root_path: str
    dest_path: str | None = None
    dir_id: str | None = None


@dataclass
class DirectoryDelta:
    """Batch of topology changes emitted by L1B Directory Sub-layer."""

    items: list[DirectoryDeltaItem] = field(default_factory=list)
    upserted: list[DirectoryNode] = field(default_factory=list)
    removed_dir_ids: list[str] = field(default_factory=list)
    full_sync: bool = False


@dataclass
class SummarizationDelta:
    """Batch of daily summary updates emitted by L1A Summarization Sub-layer."""

    updated_days: list[DaySummary] = field(default_factory=list)
    sources_scanned: int = 0
    sources_changed: int = 0

    def to_report(self) -> dict[str, Any]:
        return {
            "sources_scanned": self.sources_scanned,
            "sources_changed": self.sources_changed,
            "days_updated": [d.day for d in self.updated_days],
            "events_generated": sum(len(d.events) for d in self.updated_days),
        }


@dataclass
class ConsolidationReport:
    """Summary of an offline L2C Consolidation pass."""

    entities_merged: int = 0
    communities_updated: int = 0
    edges_decayed: int = 0
    edges_archived: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
