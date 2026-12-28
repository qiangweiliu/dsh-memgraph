"""L5A: Unified DshMemGraphPlugin facade exposing write, read, and consolidation channels."""

from __future__ import annotations

from typing import Any

from dsh_memgraph.domain.config import MemGraphConfig
from dsh_memgraph.app.container import AppContainer, build_container
from dsh_memgraph.domain.events import ConsolidationReport
from dsh_memgraph.domain.models import (
    CommunitySummary,
    DaySummary,
    EdgeType,
    ProvenancePointer,
    QueryContext,
    QueryResult,
    QueryStrategy,
    RelationScope,
    TemporalGraphEdge,
)
from dsh_memgraph.domain.ports import (
    DayExtractorPort,
    DirectoryStorePort,
    EmbeddingPort,
    FSWatcherPort,
    GraphStorePort,
    LLMPort,
    RawMemoryPort,
    SearchIndexPort,
    SummaryStorePort,
)


class DshMemGraphPlugin:
    """Thin public facade over the Hexagonal + CQRS AppContainer for SDK, CLI, MCP, and Daemon."""

    def __init__(
        self,
        config: MemGraphConfig,
        *,
        container: AppContainer | None = None,
        raw_memory: RawMemoryPort | None = None,
        summary_store: SummaryStorePort | None = None,
        directory_store: DirectoryStorePort | None = None,
        graph_store: GraphStorePort | None = None,
        search_index: SearchIndexPort | None = None,
        llm: LLMPort | None = None,
        embedding: EmbeddingPort | None = None,
        watcher: FSWatcherPort | None = None,
        extractor: DayExtractorPort | None = None,
    ) -> None:
        self.container = container or build_container(
            config,
            raw_memory=raw_memory,
            summary_store=summary_store,
            directory_store=directory_store,
            graph_store=graph_store,
            search_index=search_index,
            llm=llm,
            embedding=embedding,
            watcher=watcher,
            extractor=extractor,
        )
        self.config = self.container.config

    def __enter__(self) -> "DshMemGraphPlugin":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        self.container.close()

    # ------------------------------------------------------------------
    # Write Channel (L1 -> EventBus -> L2A)
    # ------------------------------------------------------------------
    def sync(self, force: bool = False) -> dict[str, Any]:
        """Run incremental directory reconciliation, daily summarization, and delta graph updates."""
        dir_report = self.container.directory.scan_all()
        sum_delta = self.container.summarization.sync(force=force)
        report: dict[str, Any] = {
            "directory": dir_report,
            "summarization": sum_delta.to_report(),
            "graph": self.container.graph_store.get_stats(),
        }
        if self.config.consolidation.auto_consolidate_on_sync:
            report["consolidation"] = self.consolidate().to_dict()
        return report

    def start_watching(self) -> str:
        return self.container.directory.start_watching()

    def stop_watching(self) -> None:
        self.container.directory.stop_watching()

    # ------------------------------------------------------------------
    # Consolidation Channel (L2C offline hygiene & community summaries)
    # ------------------------------------------------------------------
    def consolidate(self) -> ConsolidationReport:
        return self.container.consolidation.run()

    # ------------------------------------------------------------------
    # Read Channel (L4 strictly read-only arbitration & multi-arm retrieval)
    # ------------------------------------------------------------------
    def query(
        self,
        query: str,
        *,
        cwd: str | None = None,
        active_project: str | None = None,
        active_day: str | None = None,
        as_of: str | None = None,
        include_invalidated: bool = False,
        hydrate: bool = False,
        hydrate_context_lines: int = 3,
        top_k: int = 8,
        force_strategy: QueryStrategy | str | None = None,
    ) -> QueryResult:
        parsed_strategy: QueryStrategy | None = None
        if isinstance(force_strategy, QueryStrategy):
            parsed_strategy = force_strategy
        elif isinstance(force_strategy, str) and force_strategy:
            parsed_strategy = QueryStrategy(force_strategy)

        ctx = QueryContext(
            query=query,
            cwd=cwd,
            active_project=active_project,
            active_day=active_day,
            as_of=as_of,
            include_invalidated=include_invalidated,
            hydrate=hydrate,
            hydrate_context_lines=hydrate_context_lines,
            top_k=top_k,
            force_strategy=parsed_strategy,
        )
        return self.container.retrieval.query(ctx)

    def fetch_event_detail(self, event_id: str, context_lines: int = 3) -> dict[str, Any]:
        return self.container.retrieval.fetch_event_detail(event_id, context_lines=context_lines)

    def fetch_pointer_detail(self, pointer: ProvenancePointer, context_lines: int = 3) -> str:
        return self.container.retrieval.fetch_pointer_detail(pointer, context_lines=context_lines)

    # ------------------------------------------------------------------
    # Inspection & Observability
    # ------------------------------------------------------------------
    def list_days(self) -> list[DaySummary]:
        return self.container.summary_store.list_day_summaries()

    def get_day(self, day: str) -> DaySummary | None:
        return self.container.summary_store.get_day_summary(day)

    def list_communities(self) -> list[CommunitySummary]:
        return self.container.graph_store.list_communities()

    def list_fact_claims(
        self,
        *,
        only_valid: bool = False,
        as_of: str | None = None,
    ) -> list[TemporalGraphEdge]:
        return self.container.graph_store.list_edges(
            edge_type=EdgeType.FACT_CLAIM,
            only_valid=only_valid,
            as_of=as_of,
            include_archived=False,
        )

    def get_stats(self) -> dict[str, Any]:
        return self.container.graph_store.get_stats()

    def export_mermaid(
        self,
        scope: RelationScope | str | None = None,
        project_id: str | None = None,
        only_valid: bool = True,
        max_nodes: int = 40,
    ) -> str:
        parsed_scope: RelationScope | None = None
        if isinstance(scope, RelationScope):
            parsed_scope = scope
        elif isinstance(scope, str) and scope:
            parsed_scope = RelationScope(scope)
        return self.container.scope_view.export_mermaid(
            scope=parsed_scope,
            project_id=project_id,
            only_valid=only_valid,
            max_nodes=max_nodes,
        )
