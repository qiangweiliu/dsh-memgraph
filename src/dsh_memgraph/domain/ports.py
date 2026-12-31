"""L0: Outbound Port interfaces decoupling core layers from all external infrastructure."""

from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator


_CURRENT_LLM_LAYER: ContextVar[str] = ContextVar("dsh_memgraph_llm_layer", default="other")
_CURRENT_LLM_SESSION: ContextVar[str | None] = ContextVar("dsh_memgraph_llm_session", default=None)


@contextmanager
def llm_usage_layer(layer: str) -> Iterator[None]:
    """Tag all nested LLMPort calls with the originating architectural layer for token accounting."""
    token = _CURRENT_LLM_LAYER.set(layer)
    try:
        yield
    finally:
        _CURRENT_LLM_LAYER.reset(token)


def get_current_llm_layer() -> str:
    return _CURRENT_LLM_LAYER.get()


@contextmanager
def llm_usage_session(session_id: str | None) -> Iterator[None]:
    """Propagate DSH session_id to nested LLMPort calls for per-session model routing & token attribution."""
    token = _CURRENT_LLM_SESSION.set(session_id)
    try:
        yield
    finally:
        _CURRENT_LLM_SESSION.reset(token)


def get_current_llm_session() -> str | None:
    return _CURRENT_LLM_SESSION.get()

from dsh_memgraph.domain.events import DirectoryDeltaItem, PipelineKind, StageState
from dsh_memgraph.domain.models import (
    AnchorResolution,
    CommunitySummary,
    DaySummary,
    DirectoryNode,
    EdgeType,
    GlobalGraphView,
    GraphNode,
    LocalSubgraphView,
    MemoryEvent,
    NodeType,
    ProvenancePointer,
    RawMemoryRecord,
    RelationScope,
    TemporalGraphEdge,
    WatermarkRecord,
)


@dataclass(frozen=True)
class SearchHit:
    """Raw candidate returned by an FTS5 or Vector SearchIndexPort."""

    node_id: str
    score: float
    channel: str        # "fts5" | "vector"


class RawMemoryPort(ABC):
    """Strictly read-only port to dsh's native local memory store."""

    @abstractmethod
    def list_sources(self) -> list[Path]:
        """Enumerate raw memory sources without mutating them."""

    @abstractmethod
    def read_records(self, source_path: Path) -> list[RawMemoryRecord]:
        """Parse immutable raw records from one source file."""

    @abstractmethod
    def fetch_detail(self, pointer: ProvenancePointer, context_lines: int = 3) -> str:
        """Read exact raw text snippet referenced by a ProvenancePointer."""


class SummaryStorePort(ABC):
    """Persistence port for ingestion watermarks, daily summaries, and derived events."""

    @abstractmethod
    def get_watermark(self, source_path: str) -> WatermarkRecord | None:
        ...

    @abstractmethod
    def upsert_watermark(self, record: WatermarkRecord) -> None:
        ...

    @abstractmethod
    def save_day_summary(self, summary: DaySummary) -> None:
        ...

    @abstractmethod
    def get_day_summary(self, day: str) -> DaySummary | None:
        ...

    @abstractmethod
    def list_day_summaries(self) -> list[DaySummary]:
        ...

    @abstractmethod
    def get_event(self, event_id: str) -> MemoryEvent | None:
        ...

    @abstractmethod
    def list_events(self, day: str | None = None) -> list[MemoryEvent]:
        ...

    def record_recall_audit(self, entry: dict[str, Any]) -> None:
        """Optional physically-isolated recall audit log (never enters memory_events/graph)."""
        return None

    def list_recall_audit(self, limit: int = 30) -> list[dict[str, Any]]:
        """List recent recall audit records from isolated telemetry storage."""
        return []


class DirectoryStorePort(ABC):
    """Persistence port for live spatial directory topology."""

    @abstractmethod
    def upsert_directory(self, node: DirectoryNode) -> None:
        ...

    @abstractmethod
    def mark_missing(self, root_path: str, active_paths: set[str]) -> list[DirectoryNode]:
        ...

    @abstractmethod
    def rename_directory(self, old_path: str, new_path: str) -> list[tuple[str, str, str]]:
        """Migrate path and descendants in-place. Returns [(dir_id, old_path, new_path)]."""

    @abstractmethod
    def get_by_path(self, path: str) -> DirectoryNode | None:
        ...

    @abstractmethod
    def get_by_inode(self, inode: str, root_path: str) -> DirectoryNode | None:
        ...

    @abstractmethod
    def list_directories(self, only_existing: bool = True) -> list[DirectoryNode]:
        ...


class GraphStorePort(ABC):
    """Persistence port for the bi-temporal Relation Graph (SQLite / Kuzu / Neo4j)."""

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Optional atomic write-transaction scope (overridden by transactional adapters)."""
        yield

    @abstractmethod
    def upsert_node(self, node: GraphNode) -> None:
        ...

    @abstractmethod
    def delete_node(self, node_id: str) -> None:
        ...

    @abstractmethod
    def delete_nodes_by_day_events(self, day: str, keep_event_ids: set[str]) -> list[str]:
        """Remove obsolete event nodes for `day` during incremental day refresh."""

    @abstractmethod
    def get_node(self, node_id: str) -> GraphNode | None:
        ...

    @abstractmethod
    def list_nodes(
        self,
        node_type: NodeType | None = None,
        scope: RelationScope | None = None,
        project_id: str | None = None,
        day: str | None = None,
    ) -> list[GraphNode]:
        ...

    @abstractmethod
    def upsert_edge(self, edge: TemporalGraphEdge) -> None:
        ...

    @abstractmethod
    def invalidate_edge(self, edge_id: str, invalid_at: str, expired_at: str) -> None:
        """Non-destructively close a superseded edge with bi-temporal bounds."""

    @abstractmethod
    def archive_edge(self, edge_id: str, expired_at: str) -> None:
        """Mark a cold/decayed edge as archived without deleting audit history."""

    @abstractmethod
    def delete_edges_for_source(self, source_id: str, edge_types: set[EdgeType] | None = None) -> None:
        ...

    @abstractmethod
    def list_edges(
        self,
        node_id: str | None = None,
        scope: RelationScope | None = None,
        edge_type: EdgeType | None = None,
        only_valid: bool = False,
        as_of: str | None = None,
        include_archived: bool = False,
    ) -> list[TemporalGraphEdge]:
        ...

    @abstractmethod
    def save_community(self, community: CommunitySummary) -> None:
        ...

    @abstractmethod
    def list_communities(self) -> list[CommunitySummary]:
        ...

    @abstractmethod
    def merge_entity_nodes(self, canonical_id: str, duplicate_id: str, merged_aliases: list[str]) -> None:
        """Redirect incident edges from duplicate_id onto canonical_id and delete duplicate_id."""

    @abstractmethod
    @abstractmethod
    def get_stats(self) -> dict[str, Any]:
        ...

    def list_event_log(self, limit: int = 50) -> list[dict[str, Any]]:
        """Optional append-only Event-Sourced projection log reader."""
        return []

    def append_event_log(self, op_type: str, entity_id: str, payload: dict[str, Any] | None = None) -> None:
        """Optional append-only Event-Sourced mutation log writer."""
        return None


class SearchIndexPort(ABC):
    """Hybrid search index port supporting FTS5/BM25 lexical search and optional dense vectors."""

    @abstractmethod
    def upsert_document(
        self,
        node_id: str,
        node_type: str,
        scope: str,
        project_id: str | None,
        day: str | None,
        title: str,
        body: str,
        embedding: list[float] | None = None,
    ) -> None:
        ...

    @abstractmethod
    def delete_document(self, node_id: str) -> None:
        ...

    @abstractmethod
    def search_lexical(
        self,
        query: str,
        top_k: int = 20,
        project_id: str | None = None,
        days: list[str] | None = None,
    ) -> list[SearchHit]:
        ...

    @abstractmethod
    def search_vector(
        self,
        query_embedding: list[float],
        top_k: int = 20,
        project_id: str | None = None,
        days: list[str] | None = None,
    ) -> list[SearchHit]:
        ...

    @abstractmethod
    def has_vectors(self) -> bool:
        ...

    def rerank_late_interaction(
        self,
        query: str,
        candidate_ids: list[str],
    ) -> dict[str, float]:
        """Optional token-level Late Interaction (MaxSim) reranking score in [0, 1]."""
        return {}


class LLMPort(ABC):
    """Abstract structured-JSON LLM completion port."""

    @abstractmethod
    def is_available(self) -> bool:
        ...

    @abstractmethod
    def complete_json(self, system_prompt: str, user_payload: dict[str, Any]) -> dict[str, Any]:
        ...


class EmbeddingPort(ABC):
    """Abstract text embedding port (optional; system degrades cleanly when unavailable)."""

    @abstractmethod
    def is_available(self) -> bool:
        ...

    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]:
        ...


RawFSChangeCallback = Callable[[DirectoryDeltaItem], None]
IgnoreNamePredicate = Callable[[str], bool]


class FSWatcherPort(ABC):
    """Abstract filesystem watcher port implemented by watchdog or polling adapters."""

    @abstractmethod
    def start(
        self,
        watch_roots: list[str],
        on_event: RawFSChangeCallback,
        should_ignore: IgnoreNamePredicate | None = None,
    ) -> str:
        """Begin watching roots and return backend name."""

    @abstractmethod
    def stop(self) -> None:
        ...


class GraphScopePort(ABC):
    """Read-only port isolating L4 (Retrieval) from L2 (Graph) internal implementation details."""

    @abstractmethod
    def resolve_anchor(
        self,
        cwd: str | None = None,
        active_project: str | None = None,
    ) -> AnchorResolution:
        ...

    @abstractmethod
    def extract_local_subgraph(
        self,
        project_id: str | None,
        dir_id: str | None = None,
        max_hops: int = 2,
        only_valid: bool = True,
        as_of: str | None = None,
    ) -> LocalSubgraphView:
        ...

    @abstractmethod
    def load_global_graph(
        self,
        only_valid: bool = True,
        as_of: str | None = None,
    ) -> GlobalGraphView:
        ...

    @abstractmethod
    def export_mermaid(
        self,
        scope: RelationScope | None = None,
        project_id: str | None = None,
        only_valid: bool = True,
        max_nodes: int = 40,
    ) -> str:
        ...


class DayExtractorPort(ABC):
    """Abstract port for extracting daily MemoryEvents and FactClaims from raw records."""

    @abstractmethod
    def extract_day(self, day: str, records: list[RawMemoryRecord]) -> DaySummary:
        ...


class ExecutionObserverPort(ABC):
    """Read-only telemetry sink allowing L1/L2/L4 to emit live stage progress without coupling to UI."""

    @abstractmethod
    def start_run(
        self,
        pipeline: PipelineKind,
        title: str,
        stage_defs: list[tuple[str, str, str]],
        step_delay_ms: int = 0,
        session_id: str | None = None,
    ) -> str:
        """Start a tracked run with ordered (stage_id, layer, label) definitions and return run_id."""

    @abstractmethod
    def active_run_id(self, pipeline: PipelineKind | None = None) -> str | None:
        """Return the current thread's active run_id (optionally filtered by pipeline)."""

    @abstractmethod
    def update_stage(
        self,
        run_id: str | None,
        stage_id: str,
        state: StageState,
        summary: str = "",
        metrics: dict[str, Any] | None = None,
    ) -> None:
        """Update one stage's live state and emit a real-time progress event."""

    @abstractmethod
    def finish_run(
        self,
        run_id: str,
        status: str = "done",
        result_summary: dict[str, Any] | None = None,
    ) -> None:
        """Finalize a run snapshot and broadcast completion."""


class NullExecutionObserver(ExecutionObserverPort):
    """Zero-overhead default observer used when live UI telemetry is not attached."""

    def start_run(
        self,
        pipeline: PipelineKind,
        title: str,
        stage_defs: list[tuple[str, str, str]],
        step_delay_ms: int = 0,
        session_id: str | None = None,
    ) -> str:
        return ""

    def active_run_id(self, pipeline: PipelineKind | None = None) -> str | None:
        return None

    def update_stage(
        self,
        run_id: str | None,
        stage_id: str,
        state: StageState,
        summary: str = "",
        metrics: dict[str, Any] | None = None,
    ) -> None:
        return None

    def finish_run(
        self,
        run_id: str,
        status: str = "done",
        result_summary: dict[str, Any] | None = None,
    ) -> None:
        return None


class WorkspaceActivityPort(ABC):
    """Read-only port for capturing objective project milestones (e.g. Git commits) across watch_roots."""

    @abstractmethod
    def collect_recent_events(
        self,
        project_roots: list[str],
        *,
        days_back: int = 30,
        max_commits_per_project: int = 20,
    ) -> list[MemoryEvent]:
        ...
