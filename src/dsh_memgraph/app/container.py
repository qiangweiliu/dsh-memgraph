"""L5A: Dependency Injection container wiring L0 Ports -> L1/L2/L3/L4."""

from __future__ import annotations

import threading
from dataclasses import dataclass

from dsh_memgraph.adapters.llm.openai_compat import (
    LocalHashingEmbeddingAdapter,
    OpenAICompatEmbeddingAdapter,
    OpenAICompatLLMAdapter,
)
from dsh_memgraph.adapters.raw_memory.git_activity import GitWorkspaceActivityAdapter
from dsh_memgraph.adapters.raw_memory.local_files import LocalFileMemoryAdapter
from dsh_memgraph.adapters.storage.sqlite_bundle import SQLiteBundle
from dsh_memgraph.adapters.storage.sqlite_directory import SQLiteDirectoryAdapter
from dsh_memgraph.adapters.storage.sqlite_graph import SQLiteGraphAdapter
from dsh_memgraph.adapters.storage.sqlite_search import SQLiteSearchIndexAdapter
from dsh_memgraph.adapters.storage.sqlite_summary import SQLiteSummaryAdapter
from dsh_memgraph.adapters.watcher.watchdog_adapter import WatchdogWatcherAdapter
from dsh_memgraph.domain.config import MemGraphConfig
from dsh_memgraph.app.event_bus import EventBus
from dsh_memgraph.app.telemetry import ExecutionTraceHub, TokenUsageStore
from dsh_memgraph.domain.events import DirectoryDelta, SummarizationDelta
from dsh_memgraph.domain.ports import (
    DayExtractorPort,
    DirectoryStorePort,
    EmbeddingPort,
    FSWatcherPort,
    GraphScopePort,
    GraphStorePort,
    LLMPort,
    RawMemoryPort,
    SearchIndexPort,
    SummaryStorePort,
    WorkspaceActivityPort,
)
from dsh_memgraph.graph.consolidation import ConsolidationPipeline
from dsh_memgraph.graph.delta_builder import OnlineDeltaGraphBuilder
from dsh_memgraph.graph.scope import GraphScopeView
from dsh_memgraph.ingestion.directory.service import DirectoryService
from dsh_memgraph.ingestion.summarization.service import SummarizationService
from dsh_memgraph.retrieval.service import RetrievalService


@dataclass
class AppContainer:
    config: MemGraphConfig
    event_bus: EventBus
    trace_hub: ExecutionTraceHub
    token_usage: TokenUsageStore
    write_lock: threading.RLock
    sqlite_bundle: SQLiteBundle | None
    raw_memory: RawMemoryPort
    summary_store: SummaryStorePort
    directory_store: DirectoryStorePort
    graph_store: GraphStorePort
    search_index: SearchIndexPort
    llm: LLMPort
    embedding: EmbeddingPort
    watcher: FSWatcherPort
    workspace_activity: WorkspaceActivityPort | None
    summarization: SummarizationService
    directory: DirectoryService
    delta_builder: OnlineDeltaGraphBuilder
    scope_view: GraphScopePort
    consolidation: ConsolidationPipeline
    retrieval: RetrievalService

    def close(self) -> None:
        self.directory.stop_watching()
        if self.sqlite_bundle is not None:
            self.sqlite_bundle.close()


def build_container(
    config: MemGraphConfig,
    *,
    raw_memory: RawMemoryPort | None = None,
    summary_store: SummaryStorePort | None = None,
    directory_store: DirectoryStorePort | None = None,
    graph_store: GraphStorePort | None = None,
    search_index: SearchIndexPort | None = None,
    llm: LLMPort | None = None,
    embedding: EmbeddingPort | None = None,
    watcher: FSWatcherPort | None = None,
    extractor: DayExtractorPort | None = None,
    workspace_activity: WorkspaceActivityPort | None = None,
) -> AppContainer:
    """Assemble the complete v2 Hexagonal + CQRS dependency graph."""
    config.validate_isolation()

    needs_sqlite = any(
        p is None for p in (summary_store, directory_store, graph_store, search_index)
    )
    bundle = SQLiteBundle(config.db_path) if needs_sqlite else None

    bus = EventBus()
    trace_hub = ExecutionTraceHub()
    token_usage = TokenUsageStore(
        file_path=(config.plugin_data_path / "token_usage.json") if needs_sqlite else None,
        trace_hub=trace_hub,
    )
    write_lock = threading.RLock()

    resolved_raw = raw_memory or LocalFileMemoryAdapter(config.raw_memory_path)
    resolved_summary = summary_store or SQLiteSummaryAdapter(bundle)  # type: ignore[arg-type]
    resolved_directory = directory_store or SQLiteDirectoryAdapter(bundle)  # type: ignore[arg-type]
    resolved_graph = graph_store or SQLiteGraphAdapter(bundle)  # type: ignore[arg-type]
    resolved_search = search_index or SQLiteSearchIndexAdapter(bundle)  # type: ignore[arg-type]
    resolved_llm = llm or OpenAICompatLLMAdapter(
        config.llm,
        on_usage=lambda u: token_usage.record(
            layer=str(u.get("layer") or "other"),
            input_tokens=int(u.get("input_tokens", 0)),
            output_tokens=int(u.get("output_tokens", 0)),
            cache_read_tokens=int(u.get("cache_read_tokens", 0)),
            cache_write_tokens=int(u.get("cache_write_tokens", 0)),
            total_tokens=int(u.get("total_tokens", 0)),
            model=u.get("model"),
            session_id=u.get("session_id"),
        ),
    )
    if embedding is not None:
        resolved_embedding: EmbeddingPort = embedding
    elif config.embedding.is_ready():
        resolved_embedding = OpenAICompatEmbeddingAdapter(config.embedding)
    elif config.embedding.resolved_local_fallback():
        resolved_embedding = LocalHashingEmbeddingAdapter()
    else:
        resolved_embedding = OpenAICompatEmbeddingAdapter(config.embedding)
    resolved_watcher = watcher or WatchdogWatcherAdapter(
        ignore_patterns=config.directory.ignore_patterns,
        max_depth=config.directory.max_depth,
        poll_interval_seconds=config.directory.poll_interval_seconds,
        prefer_watchdog=config.directory.prefer_watchdog,
    )
    resolved_workspace_activity = workspace_activity or GitWorkspaceActivityAdapter()

    delta_builder = OnlineDeltaGraphBuilder(
        graph_store=resolved_graph,
        directory_store=resolved_directory,
        search_index=resolved_search,
        embedding_port=resolved_embedding,
    )
    scope_view = GraphScopeView(
        graph_store=resolved_graph,
        directory_store=resolved_directory,
    )
    consolidation = ConsolidationPipeline(
        config=config.consolidation,
        graph_store=resolved_graph,
        search_index=resolved_search,
        llm=resolved_llm,
        embedding_port=resolved_embedding,
        observer=trace_hub,
    )

    # Wire L1 -> EventBus -> L2A under the single-writer lock so live FS events never collide with sync/consolidate
    def _on_dir_delta(delta: DirectoryDelta) -> None:
        with write_lock:
            delta_builder.apply_directory_delta(delta)

    def _on_sum_delta(delta: SummarizationDelta) -> None:
        with write_lock:
            delta_builder.apply_summarization_delta(delta)

    bus.subscribe(DirectoryDelta, _on_dir_delta)
    bus.subscribe(SummarizationDelta, _on_sum_delta)

    summarization = SummarizationService(
        config=config.summarization,
        daily_export_dir=config.daily_export_path,
        raw_memory=resolved_raw,
        summary_store=resolved_summary,
        llm=resolved_llm,
        extractor=extractor,
        on_delta=bus.publish,
    )
    directory = DirectoryService(
        config=config.directory,
        store=resolved_directory,
        watcher=resolved_watcher,
        on_delta=bus.publish,
        excluded_paths=[str(config.plugin_data_path), str(config.raw_memory_path)],
    )
    retrieval = RetrievalService(
        config=config.arbitration,
        scope_port=scope_view,
        graph_store=resolved_graph,
        summary_store=resolved_summary,
        search_index=resolved_search,
        raw_memory=resolved_raw,
        llm=resolved_llm,
        embedding_port=resolved_embedding,
        observer=trace_hub,
    )

    return AppContainer(
        config=config,
        event_bus=bus,
        trace_hub=trace_hub,
        token_usage=token_usage,
        write_lock=write_lock,
        sqlite_bundle=bundle,
        raw_memory=resolved_raw,
        summary_store=resolved_summary,
        directory_store=resolved_directory,
        graph_store=resolved_graph,
        search_index=resolved_search,
        llm=resolved_llm,
        embedding=resolved_embedding,
        watcher=resolved_watcher,
        workspace_activity=resolved_workspace_activity,
        summarization=summarization,
        directory=directory,
        delta_builder=delta_builder,
        scope_view=scope_view,
        consolidation=consolidation,
        retrieval=retrieval,
    )
