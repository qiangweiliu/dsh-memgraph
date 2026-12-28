"""L2C: Background Consolidation Pipeline (Entity Resolution -> Community Summaries -> Decay)."""

from __future__ import annotations

from dsh_memgraph.domain.config import ConsolidationConfig
from dsh_memgraph.domain.events import ConsolidationReport
from dsh_memgraph.domain.ports import EmbeddingPort, GraphStorePort, LLMPort, SearchIndexPort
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
    ) -> None:
        self.config = config
        self.graph_store = graph_store
        self.search_index = search_index
        self.llm = llm
        self.embedding_port = embedding_port

    def run(self) -> ConsolidationReport:
        merged = resolve_duplicate_entities(self.graph_store, self.search_index)
        communities = rebuild_communities(
            self.graph_store,
            self.search_index,
            min_community_size=self.config.min_community_size,
            llm=self.llm,
            embedding_port=self.embedding_port,
        )
        decayed, archived = apply_edge_decay_and_archive(
            self.graph_store,
            half_life_days=self.config.decay_half_life_days,
            archive_weight_threshold=self.config.archive_weight_threshold,
        )
        return ConsolidationReport(
            entities_merged=merged,
            communities_updated=communities,
            edges_decayed=decayed,
            edges_archived=archived,
        )
