"""L2C: Background Consolidation Pipeline (Entity Resolution -> Community Summaries -> Decay)."""

from __future__ import annotations

from dsh_memgraph.domain.config import ConsolidationConfig
from dsh_memgraph.domain.events import ConsolidationReport, PipelineKind, StageState
from dsh_memgraph.domain.ports import (
    EmbeddingPort,
    ExecutionObserverPort,
    GraphStorePort,
    LLMPort,
    NullExecutionObserver,
    SearchIndexPort,
)
from dsh_memgraph.graph.consolidation.community import rebuild_communities
from dsh_memgraph.graph.consolidation.decay import apply_edge_decay_and_archive
from dsh_memgraph.graph.consolidation.entity_resolution import resolve_duplicate_entities


class ConsolidationPipeline:
    """Offline/background graph hygiene and abstraction pipeline (Cognee Memify inspired)."""

    def __init__(
        self,
        config: ConsolidationConfig,
        graph_store: GraphStorePort,
        search_index: SearchIndexPort,
        llm: LLMPort | None = None,
        embedding_port: EmbeddingPort | None = None,
        observer: ExecutionObserverPort | None = None,
    ) -> None:
        self.config = config
        self.graph_store = graph_store
        self.search_index = search_index
        self.llm = llm
        self.embedding_port = embedding_port
        self.observer = observer or NullExecutionObserver()

    def run(self) -> ConsolidationReport:
        run_id = self.observer.active_run_id(PipelineKind.CONSOLIDATE)

        self.observer.update_stage(run_id, "c_entity", StageState.RUNNING, summary="扫描重复实体别名")
        merged = resolve_duplicate_entities(self.graph_store, self.search_index)
        self.observer.update_stage(
            run_id, "c_entity", StageState.DONE, summary=f"合并 {merged} 个重复实体", metrics={"entities_merged": merged}
        )

        self.observer.update_stage(run_id, "c_community", StageState.RUNNING, summary="执行标签传播社区聚类")
        communities = rebuild_communities(
            self.graph_store,
            self.search_index,
            min_community_size=self.config.min_community_size,
            llm=self.llm,
            embedding_port=self.embedding_port,
        )
        self.observer.update_stage(
            run_id,
            "c_community",
            StageState.DONE,
            summary=f"生成 {communities} 个社区摘要",
            metrics={"communities_updated": communities},
        )

        self.observer.update_stage(run_id, "c_decay", StageState.RUNNING, summary="重算老化边权重与冷归档")
        decayed, archived = apply_edge_decay_and_archive(
            self.graph_store,
            half_life_days=self.config.decay_half_life_days,
            archive_weight_threshold=self.config.archive_weight_threshold,
        )
        self.observer.update_stage(
            run_id,
            "c_decay",
            StageState.DONE,
            summary=f"衰减 {decayed} 条边，冷归档 {archived} 条边",
            metrics={"edges_decayed": decayed, "edges_archived": archived},
        )
        return ConsolidationReport(
            entities_merged=merged,
            communities_updated=communities,
            edges_decayed=decayed,
            edges_archived=archived,
        )
