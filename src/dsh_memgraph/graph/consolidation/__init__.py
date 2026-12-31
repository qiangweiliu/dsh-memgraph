"""L2C: Background Consolidation Pipeline (Entity Resolution -> Community Summaries -> Decay)."""

from __future__ import annotations

from dsh_memgraph.domain.cancellation import NEVER_CANCELLED, CancellationToken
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
from dsh_memgraph.graph.consolidation.sleep_time import run_sleep_time_consolidation


class ConsolidationPipeline:
    """Offline/background graph hygiene pipeline with per-stage atomic checkpoints.

    Interruption Policy (`checkpoint_paused`):
    - Each of the 3 idempotent phases (entity merge, community clustering, edge decay) commits
      inside its own shielded atomic transaction.
    - If interrupted between phases, all completed phases are preserved (never wasted or torn),
      and remaining phases are skipped cleanly until the next consolidation trigger.
    """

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

    def run(self, cancel_token: CancellationToken | None = None) -> ConsolidationReport:
        token = cancel_token or NEVER_CANCELLED
        run_id = self.observer.active_run_id(PipelineKind.CONSOLIDATE)
        completed_stages: list[str] = []
        merged = 0
        communities = 0
        decayed = 0
        archived = 0

        # Checkpoint 1: Entity alias resolution
        token.raise_if_cancelled(
            "c_entity",
            policy="checkpoint_paused",
            partial_result={
                "completed_stages": list(completed_stages),
                "entities_merged": merged,
                "communities_updated": communities,
                "edges_decayed": decayed,
                "edges_archived": archived,
            },
        )
        self.observer.update_stage(run_id, "c_entity", StageState.RUNNING, summary="扫描重复实体别名")
        with token.shield(), self.graph_store.atomic():
            merged = resolve_duplicate_entities(self.graph_store, self.search_index)
        completed_stages.append("c_entity")
        self.observer.update_stage(
            run_id, "c_entity", StageState.DONE, summary=f"合并 {merged} 个重复实体", metrics={"entities_merged": merged}
        )

        # Checkpoint 2: Community clustering & summaries
        token.raise_if_cancelled(
            "c_community",
            policy="checkpoint_paused",
            partial_result={
                "completed_stages": list(completed_stages),
                "entities_merged": merged,
                "communities_updated": communities,
                "edges_decayed": decayed,
                "edges_archived": archived,
            },
        )
        self.observer.update_stage(run_id, "c_community", StageState.RUNNING, summary="执行标签传播社区聚类")
        with token.shield(), self.graph_store.atomic():
            communities = rebuild_communities(
                self.graph_store,
                self.search_index,
                min_community_size=self.config.min_community_size,
                llm=self.llm,
                embedding_port=self.embedding_port,
            )
        completed_stages.append("c_community")
        self.observer.update_stage(
            run_id,
            "c_community",
            StageState.DONE,
            summary=f"生成 {communities} 个社区摘要",
            metrics={"communities_updated": communities},
        )

        # Checkpoint 3: Edge weight decay & cold archiving
        token.raise_if_cancelled(
            "c_decay",
            policy="checkpoint_paused",
            partial_result={
                "completed_stages": list(completed_stages),
                "entities_merged": merged,
                "communities_updated": communities,
                "edges_decayed": decayed,
                "edges_archived": archived,
            },
        )
        self.observer.update_stage(run_id, "c_decay", StageState.RUNNING, summary="重算老化边权重与冷归档")
        with token.shield(), self.graph_store.atomic():
            decayed, archived = apply_edge_decay_and_archive(
                self.graph_store,
                half_life_days=self.config.decay_half_life_days,
                archive_weight_threshold=self.config.archive_weight_threshold,
                search_index=self.search_index,
            )
        completed_stages.append("c_decay")
        self.observer.update_stage(
            run_id,
            "c_decay",
            StageState.DONE,
            summary=f"衰减 {decayed} 条边，冷归档 {archived} 条边",
            metrics={"edges_decayed": decayed, "edges_archived": archived},
        )

        # Checkpoint 4: Sleep-Time Compute (Procedural distillation, A-MEM evolution, Hindsight beliefs)
        procedural_distilled = 0
        beliefs_reinforced = 0
        events_evolved = 0
        token.raise_if_cancelled(
            "c_sleep",
            policy="checkpoint_paused",
            partial_result={
                "completed_stages": list(completed_stages),
                "entities_merged": merged,
                "communities_updated": communities,
                "edges_decayed": decayed,
                "edges_archived": archived,
            },
        )
        self.observer.update_stage(run_id, "c_sleep", StageState.RUNNING, summary="Sleep-Time 技能提炼、A-MEM 演化与信念校准")
        with token.shield(), self.graph_store.atomic():
            procedural_distilled, beliefs_reinforced, events_evolved = run_sleep_time_consolidation(
                self.graph_store,
                self.search_index,
                embedding_port=self.embedding_port,
            )
        completed_stages.append("c_sleep")
        self.observer.update_stage(
            run_id,
            "c_sleep",
            StageState.DONE,
            summary=f"提炼技能={procedural_distilled} | 演化={events_evolved} | 信念强化={beliefs_reinforced}",
            metrics={
                "procedural_rules_distilled": procedural_distilled,
                "beliefs_reinforced": beliefs_reinforced,
                "events_evolved": events_evolved,
            },
        )
        return ConsolidationReport(
            entities_merged=merged,
            communities_updated=communities,
            edges_decayed=decayed,
            edges_archived=archived,
            procedural_rules_distilled=procedural_distilled,
            beliefs_reinforced=beliefs_reinforced,
            events_evolved=events_evolved,
        )
