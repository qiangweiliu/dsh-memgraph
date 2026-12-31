"""L0: Pure domain models and value objects (zero external IO or SDK dependencies)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

from dsh_memgraph.domain.cancellation import CancellationToken

from dsh_memgraph.domain.exceptions import ProvenanceError


class NodeType(str, Enum):
    WORKSPACE = "workspace"
    PROJECT = "project"
    DIRECTORY = "directory"
    DAY = "day"
    EVENT = "event"
    ENTITY = "entity"
    COMMUNITY = "community"
    PROCEDURAL = "procedural"            # Distilled pitfall -> root-cause -> fix playbook
    FORESIGHT = "foresight"              # EverMemOS pending future intent / commitment


class EdgeType(str, Enum):
    PARENT_OF = "PARENT_OF"              # Workspace -> Project -> Directory -> Subdirectory
    BELONGS_TO = "BELONGS_TO"            # Directory / Event -> Project
    OCCURRED_ON = "OCCURRED_ON"          # Event -> Day
    INVOLVES_DIR = "INVOLVES_DIR"        # Event -> Directory
    MENTIONS = "MENTIONS"                # Event -> Entity
    FACT_CLAIM = "FACT_CLAIM"            # Subject (Project/Entity) -> Object (Entity) with bi-temporal bounds
    RELATES_TO = "RELATES_TO"            # Event <-> Event or Project <-> Project
    IN_COMMUNITY = "IN_COMMUNITY"        # Event / Entity -> Community
    CAUSED_BY = "CAUSED_BY"              # MAGMA causal: Pitfall/Playbook -> Cause Event/Entity
    RESOLVED_BY = "RESOLVED_BY"          # MAGMA causal + A-MEM evolution: Pitfall Event -> Fix Event/Playbook
    IMPORTS = "IMPORTS"                  # Repo Map: Directory/Project dependency link
    FOLLOWS_UP = "FOLLOWS_UP"            # EverMemOS Foresight: Event -> Future Intent / Reminder


class MemoryLayer(str, Enum):
    """Cognitive memory taxonomy separating experiences, beliefs, and reusable playbooks."""

    EPISODIC = "episodic"
    SEMANTIC = "semantic"
    PROCEDURAL = "procedural"


class GraphView(str, Enum):
    """MAGMA orthogonal relational graph views preventing cross-dimension diffusion bleed."""

    SPATIAL = "spatial"
    TEMPORAL = "temporal"
    CAUSAL = "causal"
    SEMANTIC = "semantic"


def default_graph_view_for_edge(edge_type: EdgeType) -> GraphView:
    if edge_type in {EdgeType.PARENT_OF, EdgeType.BELONGS_TO, EdgeType.INVOLVES_DIR, EdgeType.IMPORTS}:
        return GraphView.SPATIAL
    if edge_type == EdgeType.OCCURRED_ON:
        return GraphView.TEMPORAL
    if edge_type in {EdgeType.CAUSED_BY, EdgeType.RESOLVED_BY}:
        return GraphView.CAUSAL
    return GraphView.SEMANTIC


class RelationScope(str, Enum):
    LOCAL = "local"
    GLOBAL = "global"


class DayStatus(str, Enum):
    ACTIVE = "active"
    FINALIZED = "finalized"


class QueryStrategy(str, Enum):
    LOCAL = "local"
    GLOBAL = "global"
    HYBRID_ESCALATE = "hybrid_escalate"


@dataclass(frozen=True)
class ProvenancePointer:
    """Immutable, verifiable pointer back to dsh's read-only raw local memory."""

    source_path: str
    start_line: int | None = None
    end_line: int | None = None
    record_ids: tuple[str, ...] = ()
    session_id: str | None = None
    time_start: str | None = None
    time_end: str | None = None
    excerpt: str = ""

    def __post_init__(self) -> None:
        if not self.source_path or not self.source_path.strip():
            raise ProvenanceError("ProvenancePointer requires a non-empty source_path.")
        if self.start_line is None and not self.record_ids and not self.time_start:
            raise ProvenanceError(
                "ProvenancePointer requires at least one locator (start_line, record_ids, or time_start)."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "record_ids": list(self.record_ids),
            "session_id": self.session_id,
            "time_start": self.time_start,
            "time_end": self.time_end,
            "excerpt": self.excerpt,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProvenancePointer":
        return cls(
            source_path=str(data["source_path"]),
            start_line=data.get("start_line"),
            end_line=data.get("end_line"),
            record_ids=tuple(data.get("record_ids", ())),
            session_id=data.get("session_id"),
            time_start=data.get("time_start"),
            time_end=data.get("time_end"),
            excerpt=str(data.get("excerpt", "")),
        )


@dataclass(frozen=True)
class RawMemoryRecord:
    """Single immutable episode record read from dsh's local raw memory."""

    record_id: str
    timestamp: str              # ISO-8601
    day: str                    # YYYY-MM-DD
    content: str
    source_path: str
    start_line: int | None = None
    end_line: int | None = None
    session_id: str | None = None
    role: str = "user"
    cwd: str | None = None
    tags: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WatermarkRecord:
    """Tracks incremental ingestion progress for one raw dsh source file."""

    source_path: str
    file_mtime: float
    file_size: int
    last_line: int
    content_hash: str
    updated_at: str = ""


@dataclass(frozen=True)
class FactClaim:
    """Structured semantic claim extracted from an event for bi-temporal conflict resolution."""

    subject: str
    predicate: str
    obj: str
    occurred_at: str
    confidence: float = 0.8

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FactClaim":
        return cls(
            subject=str(data["subject"]),
            predicate=str(data["predicate"]),
            obj=str(data["obj"]),
            occurred_at=str(data.get("occurred_at", "")),
            confidence=float(data.get("confidence", 0.8)),
        )


@dataclass
class MemoryEvent:
    """Derived atomic event summarized from raw dsh memory, with mandatory provenance."""

    event_id: str
    day: str                    # YYYY-MM-DD
    title: str
    summary: str
    occurred_at: str            # ISO-8601 real-world event timestamp
    importance: float = 0.7
    event_kind: str = "task"    # "task" | "decision" | "discussion" | "preference" | "constraint"
    memory_layer: str = "episodic"    # "episodic" | "semantic" | "procedural"
    source_origin: str = "user_fact"  # "user_fact" | "tool_log" | "agent_output" | "workspace_activity"
    mem_cube_scope: str = "global"    # MemOS MemCube scope: "user" | "project" | "global"
    source_turns: int = 1
    confidence: float = 0.8
    support_count: int = 1
    contradict_count: int = 0
    decisions: list[str] = field(default_factory=list)
    pitfalls: list[str] = field(default_factory=list)
    process_steps: list[str] = field(default_factory=list)
    foresight_items: list[str] = field(default_factory=list)
    fact_claims: list[FactClaim] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    related_paths: list[str] = field(default_factory=list)
    provenance: list[ProvenancePointer] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "day": self.day,
            "title": self.title,
            "summary": self.summary,
            "occurred_at": self.occurred_at,
            "importance": self.importance,
            "event_kind": self.event_kind,
            "memory_layer": self.memory_layer,
            "source_origin": self.source_origin,
            "mem_cube_scope": self.mem_cube_scope,
            "source_turns": self.source_turns,
            "confidence": self.confidence,
            "support_count": self.support_count,
            "contradict_count": self.contradict_count,
            "decisions": list(self.decisions),
            "pitfalls": list(self.pitfalls),
            "process_steps": list(self.process_steps),
            "foresight_items": list(self.foresight_items),
            "fact_claims": [c.to_dict() for c in self.fact_claims],
            "entities": list(self.entities),
            "related_paths": list(self.related_paths),
            "provenance": [p.to_dict() for p in self.provenance],
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MemoryEvent":
        return cls(
            event_id=str(data["event_id"]),
            day=str(data["day"]),
            title=str(data["title"]),
            summary=str(data["summary"]),
            occurred_at=str(data.get("occurred_at") or f"{data['day']}T00:00:00"),
            importance=float(data.get("importance", 0.7)),
            event_kind=str(data.get("event_kind", "task")),
            memory_layer=str(data.get("memory_layer", "episodic")),
            source_origin=str(data.get("source_origin", "user_fact")),
            mem_cube_scope=str(data.get("mem_cube_scope", "global")),
            source_turns=int(data.get("source_turns", 1)),
            confidence=float(data.get("confidence", 0.8)),
            support_count=int(data.get("support_count", 1)),
            contradict_count=int(data.get("contradict_count", 0)),
            decisions=list(data.get("decisions", [])),
            pitfalls=list(data.get("pitfalls", [])),
            process_steps=list(data.get("process_steps", [])),
            foresight_items=list(data.get("foresight_items", [])),
            fact_claims=[FactClaim.from_dict(c) for c in data.get("fact_claims", [])],
            entities=list(data.get("entities", [])),
            related_paths=list(data.get("related_paths", [])),
            provenance=[ProvenancePointer.from_dict(p) for p in data.get("provenance", [])],
            created_at=str(data.get("created_at", "")),
            updated_at=str(data.get("updated_at", "")),
        )


@dataclass
class DaySummary:
    """Plugin-derived daily summary containing key events and provenance index."""

    day: str
    overview: str
    events: list[MemoryEvent] = field(default_factory=list)
    source_files: list[str] = field(default_factory=list)
    record_count: int = 0
    status: DayStatus = DayStatus.ACTIVE
    updated_at: str = ""

    @property
    def is_finalized(self) -> bool:
        return self.status == DayStatus.FINALIZED

    def to_dict(self) -> dict[str, Any]:
        return {
            "day": self.day,
            "overview": self.overview,
            "events": [e.to_dict() for e in self.events],
            "source_files": list(self.source_files),
            "record_count": self.record_count,
            "status": self.status.value,
            "is_finalized": self.is_finalized,
            "updated_at": self.updated_at,
        }


@dataclass
class DirectoryNode:
    """Spatial topology node tracked in real time by L1B Directory Sub-layer."""

    dir_id: str
    path: str
    name: str
    parent_path: str | None
    root_path: str
    is_project: bool = False
    project_root: str | None = None
    project_markers: list[str] = field(default_factory=list)
    project_summary: str = ""
    sample_files: list[str] = field(default_factory=list)
    file_briefs: dict[str, str] = field(default_factory=dict)
    file_ranks: dict[str, float] = field(default_factory=dict)
    scoped_rules: list[str] = field(default_factory=list)
    role_tag: str = ""
    dir_mtime_ns: int = 0
    content_fingerprint: str = ""
    depth: int = 0
    inode: str | None = None
    exists: bool = True
    updated_at: str = ""


@dataclass
class GraphNode:
    """Heterogeneous node inside L2 Relation & Temporal Graph.

    Typed cross-layer fields (`summary`, `importance`, `path`, `related_paths`, `provenance`)
    are promoted onto the model contract so L2 and L4 never rely on fragile ad-hoc dict keys.
    """

    node_id: str
    node_type: NodeType
    label: str
    scope: RelationScope = RelationScope.GLOBAL
    project_id: str | None = None
    day: str | None = None
    aliases: list[str] = field(default_factory=list)
    properties: dict[str, Any] = field(default_factory=dict)
    updated_at: str = ""

    @property
    def summary_text(self) -> str:
        return str(
            self.properties.get("summary")
            or self.properties.get("overview")
            or self.properties.get("path")
            or self.label
        )

    @property
    def importance_score(self) -> float:
        return float(self.properties.get("importance", 0.65))

    @property
    def path_str(self) -> str | None:
        val = self.properties.get("path")
        return str(val) if val else None

    @property
    def related_paths_list(self) -> list[str]:
        raw = self.properties.get("related_paths")
        if isinstance(raw, list) and raw:
            return [str(p) for p in raw]
        return [self.path_str] if self.path_str else []

    @property
    def provenance_list(self) -> list[ProvenancePointer]:
        raw = self.properties.get("provenance")
        if not isinstance(raw, list):
            return []
        return [ProvenancePointer.from_dict(p) for p in raw]

    @property
    def searchable_text(self) -> str:
        parts = [self.label, *self.aliases]
        for key in ("summary", "overview", "path"):
            val = self.properties.get(key)
            if val:
                parts.append(str(val))
        for key in ("decisions", "entities", "related_paths"):
            vals = self.properties.get(key)
            if isinstance(vals, list):
                parts.extend(str(v) for v in vals)
        return " ".join(parts)


@dataclass
class TemporalGraphEdge:
    """Bi-temporal directed weighted edge (Zep/Graphiti inspired)."""

    edge_id: str
    source_id: str
    target_id: str
    edge_type: EdgeType
    scope: RelationScope = RelationScope.GLOBAL
    graph_view: GraphView | None = None
    weight: float = 1.0
    support_count: int = 1
    valid_at: str | None = None           # When fact became true in real world
    invalid_at: str | None = None         # When fact stopped being true (None => currently valid)
    created_at: str = ""                  # Transaction time when ingested
    expired_at: str | None = None         # Transaction time when superseded/archived
    supersedes_edge_id: str | None = None
    archived: bool = False
    properties: dict[str, Any] = field(default_factory=dict)
    updated_at: str = ""

    def __post_init__(self) -> None:
        if self.graph_view is None:
            self.graph_view = default_graph_view_for_edge(self.edge_type)
        elif isinstance(self.graph_view, str):
            self.graph_view = GraphView(self.graph_view)

    @property
    def claim_predicate(self) -> str | None:
        val = self.properties.get("predicate")
        return str(val) if val else None

    @property
    def claim_subject(self) -> str | None:
        val = self.properties.get("subject")
        return str(val) if val else None

    @property
    def claim_object(self) -> str | None:
        val = self.properties.get("object")
        return str(val) if val else None

    def is_valid_at(self, as_of: str | None = None) -> bool:
        if self.archived:
            return False
        if as_of is None:
            return self.invalid_at is None
        if self.valid_at and self.valid_at > as_of:
            return False
        if self.invalid_at and self.invalid_at <= as_of:
            return False
        return True


@dataclass(frozen=True)
class AnchorResolution:
    """Typed result of resolving runtime CWD / active project against L2B scope view."""

    project_id: str | None = None
    dir_id: str | None = None
    project_name: str | None = None


@dataclass(frozen=True)
class LocalSubgraphView:
    """Typed Local Subgraph snapshot returned across the L2B -> L4 port boundary."""

    nodes: dict[str, GraphNode]
    edges: list[TemporalGraphEdge]
    anchor_distances: dict[str, int]


@dataclass(frozen=True)
class GlobalGraphView:
    """Typed Global Graph snapshot returned across the L2B -> L4 port boundary."""

    nodes: dict[str, GraphNode]
    edges: list[TemporalGraphEdge]


@dataclass
class CommunitySummary:
    """High-level thematic cluster summary generated by L2C Consolidation."""

    community_id: str
    title: str
    summary: str
    member_node_ids: list[str] = field(default_factory=list)
    project_ids: list[str] = field(default_factory=list)
    updated_at: str = ""


@dataclass
class QueryContext:
    """Raw runtime request passed from dsh into L4 Arbitration & Retrieval."""

    query: str
    session_id: str | None = None
    cwd: str | None = None
    active_project: str | None = None
    active_day: str | None = None
    as_of: str | None = None
    include_invalidated: bool = False
    hydrate: bool = False
    hydrate_context_lines: int = 3
    top_k: int = 8
    force_strategy: QueryStrategy | None = None
    traceparent: str | None = None
    cancel_token: CancellationToken | None = field(default=None, repr=False, compare=False)


@dataclass
class ResolvedContext:
    """Output of L4 Context Grounding before arbitration."""

    query: str
    anchor_project_id: str | None = None
    anchor_dir_id: str | None = None
    active_project_name: str | None = None
    known_project_names: list[str] = field(default_factory=list)
    detected_days: list[str] = field(default_factory=list)
    as_of: str | None = None
    include_invalidated: bool = False


@dataclass
class ArbitrationDecision:
    """Observable routing trace produced by L4 Two-Stage Arbiter."""

    strategy: QueryStrategy
    confidence: float
    stage: str                  # "rule" | "llm" | "forced"
    reasons: list[str] = field(default_factory=list)
    anchor_project_id: str | None = None
    anchor_dir_id: str | None = None
    detected_days: list[str] = field(default_factory=list)
    as_of: str | None = None
    include_invalidated: bool = False
    escalated_to_global: bool = False
    arms_used: list[str] = field(default_factory=list)
    active_views: list[str] = field(
        default_factory=lambda: ["spatial", "temporal", "causal", "semantic"]
    )
    token_budget: int = 1800
    crag_verdict: str = "correct"        # "correct" | "ambiguous" | "incorrect"
    trace_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["strategy"] = self.strategy.value
        return data


@dataclass
class QueryPlan:
    """Execution plan emitted by the arbiter for the multi-arm retrieval pipeline."""

    decision: ArbitrationDecision
    top_k: int
    hydrate: bool = False
    hydrate_context_lines: int = 3


@dataclass
class RetrievalHit:
    """Fused retrieval candidate with graph neighborhood, RRF breakdown, and provenance."""

    node_id: str
    node_type: str
    title: str
    summary: str
    score: float
    scope_used: str             # "local" | "global"
    day: str | None = None
    occurred_at: str | None = None
    event_kind: str | None = None
    memory_layer: str | None = None
    source_origin: str | None = None
    source_turns: int | None = None
    confidence: float | None = None
    arm_ranks: dict[str, int] = field(default_factory=dict)
    decisions: list[str] = field(default_factory=list)
    pitfalls: list[str] = field(default_factory=list)
    process_steps: list[str] = field(default_factory=list)
    foresight_items: list[str] = field(default_factory=list)
    related_paths: list[str] = field(default_factory=list)
    stale_paths: list[str] = field(default_factory=list)
    related_nodes: list[dict[str, Any]] = field(default_factory=list)
    provenance: list[ProvenancePointer] = field(default_factory=list)
    hydrated_snippets: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "node_type": self.node_type,
            "title": self.title,
            "summary": self.summary,
            "score": round(self.score, 5),
            "scope_used": self.scope_used,
            "day": self.day,
            "occurred_at": self.occurred_at,
            "event_kind": self.event_kind,
            "memory_layer": self.memory_layer,
            "source_origin": self.source_origin,
            "source_turns": self.source_turns,
            "confidence": self.confidence,
            "arm_ranks": dict(self.arm_ranks),
            "decisions": list(self.decisions),
            "pitfalls": list(self.pitfalls),
            "process_steps": list(self.process_steps),
            "foresight_items": list(self.foresight_items),
            "related_paths": list(self.related_paths),
            "stale_paths": list(self.stale_paths),
            "related_nodes": list(self.related_nodes),
            "provenance": [p.to_dict() for p in self.provenance],
            "hydrated_snippets": list(self.hydrated_snippets),
        }


@dataclass
class QueryResult:
    """Final response returned by L4 RetrievalService to L5 transports and dsh."""

    query: str
    decision: ArbitrationDecision
    hits: list[RetrievalHit] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "decision": self.decision.to_dict(),
            "hits": [h.to_dict() for h in self.hits],
        }
