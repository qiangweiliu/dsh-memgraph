"""L0: Standardized Delta events flowing from L1 (Ingestion) -> L2 (Graph) and L2C reports."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

from dsh_memgraph.domain.cancellation import CancellationToken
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
    cancel_token: CancellationToken | None = field(default=None, repr=False, compare=False)


@dataclass
class SummarizationDelta:
    """Batch of daily summary updates emitted by L1A Summarization Sub-layer."""

    updated_days: list[DaySummary] = field(default_factory=list)
    sources_scanned: int = 0
    sources_changed: int = 0
    cancel_token: CancellationToken | None = field(default=None, repr=False, compare=False)

    def to_report(self) -> dict[str, Any]:
        return {
            "sources_scanned": self.sources_scanned,
            "sources_changed": self.sources_changed,
            "days_updated": [d.day for d in self.updated_days],
            "events_generated": sum(len(d.events) for d in self.updated_days),
        }


@dataclass
class ConsolidationReport:
    """Summary of an offline L2C Consolidation / Sleep-Time Compute pass."""

    entities_merged: int = 0
    communities_updated: int = 0
    edges_decayed: int = 0
    edges_archived: int = 0
    procedural_rules_distilled: int = 0
    beliefs_reinforced: int = 0
    events_evolved: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PipelineKind(str, Enum):
    QUERY = "query"
    SYNC = "sync"
    CONSOLIDATE = "consolidate"


class StageState(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    DONE = "done"
    ESCALATED = "escalated"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"
    ERROR = "error"


@dataclass
class ExecutionStageSnapshot:
    """Observable state of a single node in a pipeline execution flow diagram."""

    stage_id: str
    layer: str
    label: str
    state: StageState = StageState.IDLE
    started_at: str | None = None
    ended_at: str | None = None
    duration_ms: float | None = None
    summary: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["state"] = self.state.value
        return data


@dataclass
class ExecutionRunSnapshot:
    """Complete live or historical snapshot of one plugin execution run."""

    run_id: str
    pipeline: PipelineKind
    title: str
    session_id: str | None = None
    trace_id: str | None = None
    span_id: str | None = None
    parent_span_id: str | None = None
    otel_attributes: dict[str, Any] = field(default_factory=dict)
    status: str = "running"         # "running" | "done" | "cancelled" | "error"
    current_stage_id: str | None = None
    started_at: str = ""
    ended_at: str | None = None
    duration_ms: float | None = None
    stages: dict[str, ExecutionStageSnapshot] = field(default_factory=dict)
    stage_order: list[str] = field(default_factory=list)
    timeline: list[dict[str, Any]] = field(default_factory=list)
    result_summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "pipeline": self.pipeline.value,
            "title": self.title,
            "session_id": self.session_id,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "otel_attributes": dict(self.otel_attributes),
            "status": self.status,
            "current_stage_id": self.current_stage_id,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "duration_ms": self.duration_ms,
            "stage_order": list(self.stage_order),
            "stages": {k: v.to_dict() for k, v in self.stages.items()},
            "timeline": list(self.timeline),
            "result_summary": dict(self.result_summary),
        }
