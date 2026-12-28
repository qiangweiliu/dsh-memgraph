"""L4 RetrievalService: Strictly read-only Grounding -> Arbiter -> Multi-Arm RRF -> Hydration."""

from __future__ import annotations

from typing import Any

from dsh_memgraph.domain.config import ArbitrationConfig
from dsh_memgraph.domain.models import (
    ProvenancePointer,
    QueryContext,
    QueryResult,
    QueryStrategy,
    RetrievalHit,
)
from dsh_memgraph.domain.ports import (
    EmbeddingPort,
    GraphScopePort,
    GraphStorePort,
    LLMPort,
    RawMemoryPort,
    SearchIndexPort,
    SummaryStorePort,
)
from dsh_memgraph.retrieval.arbiter import TwoStageArbiter
from dsh_memgraph.retrieval.arms.graph_ppr import GraphPPRArm
from dsh_memgraph.retrieval.arms.lexical_fts import LexicalFTSArm
from dsh_memgraph.retrieval.arms.semantic_vec import SemanticVectorArm
from dsh_memgraph.retrieval.fusion import RRFFusionEngine
from dsh_memgraph.retrieval.grounding import ContextGrounder


class RetrievalService:
    """L4 Read Channel: executes arbitrated multi-arm retrieval with zero write side effects."""

    def __init__(
        self,
        config: ArbitrationConfig,
        scope_port: GraphScopePort,
        graph_store: GraphStorePort,
        summary_store: SummaryStorePort,
        search_index: SearchIndexPort,
        raw_memory: RawMemoryPort,
        llm: LLMPort | None = None,
        embedding_port: EmbeddingPort | None = None,
    ) -> None:
        self.config = config
        self.graph_store = graph_store
        self.summary_store = summary_store
        self.raw_memory = raw_memory
        self.grounder = ContextGrounder(scope_port, graph_store)
        self.arbiter = TwoStageArbiter(config, llm=llm)
        self.ppr_arm = GraphPPRArm(scope_port, config)
        self.fts_arm = LexicalFTSArm(search_index)
        self.vec_arm = SemanticVectorArm(search_index, embedding_port=embedding_port)
        self.fusion = RRFFusionEngine(config, graph_store)

    def query(self, ctx: QueryContext) -> QueryResult:
        resolved = self.grounder.ground(ctx)
        plan = self.arbiter.plan(ctx, resolved)
        decision = plan.decision
        only_valid = not decision.include_invalidated

        if decision.strategy == QueryStrategy.LOCAL:
            hits = self._execute_local(
                query=ctx.query,
                project_id=decision.anchor_project_id,
                dir_id=decision.anchor_dir_id,
                detected_days=decision.detected_days,
                only_valid=only_valid,
                as_of=decision.as_of,
                top_k=plan.top_k,
                arms_tracker=decision.arms_used,
            )
        elif decision.strategy == QueryStrategy.GLOBAL:
            hits = self._execute_global(
                query=ctx.query,
                detected_days=decision.detected_days,
                only_valid=only_valid,
                as_of=decision.as_of,
                top_k=plan.top_k,
                arms_tracker=decision.arms_used,
            )
        else:
            local_hits = self._execute_local(
                query=ctx.query,
                project_id=decision.anchor_project_id,
                dir_id=decision.anchor_dir_id,
                detected_days=decision.detected_days,
                only_valid=only_valid,
                as_of=decision.as_of,
                top_k=plan.top_k,
                arms_tracker=decision.arms_used,
            )
            if self.fusion.should_escalate(local_hits):
                decision.escalated_to_global = True
                top_score = local_hits[0].score if local_hits else 0.0
                decision.reasons.append(
                    f"Escalated to GLOBAL (local_hits={len(local_hits)}, top_score={top_score:.4f})"
                )
                global_hits = self._execute_global(
                    query=ctx.query,
                    detected_days=decision.detected_days,
                    only_valid=only_valid,
                    as_of=decision.as_of,
                    top_k=plan.top_k,
                    arms_tracker=decision.arms_used,
                )
                hits = self.fusion.merge_hits(local_hits, global_hits, plan.top_k)
            else:
                hits = local_hits

        if plan.hydrate:
            self._hydrate_hits(hits, context_lines=plan.hydrate_context_lines)

        return QueryResult(query=ctx.query, decision=decision, hits=hits)

    def fetch_event_detail(self, event_id: str, context_lines: int = 3) -> dict[str, Any]:
        """On-demand Provenance Hydration: follow an event's pointers back to dsh raw memory."""
        event = self.summary_store.get_event(event_id)
        if event is None:
            return {"found": False, "event_id": event_id, "snippets": []}
        snippets = [
            {
                "pointer": p.to_dict(),
                "raw_content": self.raw_memory.fetch_detail(p, context_lines=context_lines),
            }
            for p in event.provenance
        ]
        return {"found": True, "event": event.to_dict(), "snippets": snippets}

    def fetch_pointer_detail(self, pointer: ProvenancePointer, context_lines: int = 3) -> str:
        return self.raw_memory.fetch_detail(pointer, context_lines=context_lines)

    def _execute_local(
        self,
        query: str,
        project_id: str | None,
        dir_id: str | None,
        detected_days: list[str],
        only_valid: bool,
        as_of: str | None,
        top_k: int,
        arms_tracker: list[str],
    ) -> list[RetrievalHit]:
        arm_results = {
            "graph_ppr_local": self.ppr_arm.recall_local(
                query=query,
                project_id=project_id,
                dir_id=dir_id,
                detected_days=detected_days,
                only_valid=only_valid,
                as_of=as_of,
                top_k=max(top_k * 2, 16),
            ),
            "fts5_local": self.fts_arm.recall(
                query=query,
                top_k=max(top_k * 2, 16),
                project_id=project_id,
                days=detected_days or None,
            ),
        }
        if self.vec_arm.is_ready():
            arm_results["vector_local"] = self.vec_arm.recall(
                query=query,
                top_k=max(top_k * 2, 16),
                project_id=project_id,
                days=detected_days or None,
            )
        for name in arm_results:
            if name not in arms_tracker:
                arms_tracker.append(name)

        return self.fusion.fuse(
            arm_results=arm_results,
            scope_used="local",
            top_k=top_k,
            detected_days=detected_days,
            only_valid=only_valid,
            as_of=as_of,
            allowed_project_id=project_id,
        )

    def _execute_global(
        self,
        query: str,
        detected_days: list[str],
        only_valid: bool,
        as_of: str | None,
        top_k: int,
        arms_tracker: list[str],
    ) -> list[RetrievalHit]:
        arm_results = {
            "graph_ppr_global": self.ppr_arm.recall_global(
                query=query,
                detected_days=detected_days,
                only_valid=only_valid,
                as_of=as_of,
                top_k=max(top_k * 2, 20),
            ),
            "fts5_global": self.fts_arm.recall(
                query=query,
                top_k=max(top_k * 2, 20),
                project_id=None,
                days=detected_days or None,
            ),
        }
        if self.vec_arm.is_ready():
            arm_results["vector_global"] = self.vec_arm.recall(
                query=query,
                top_k=max(top_k * 2, 20),
                project_id=None,
                days=detected_days or None,
            )
        for name in arm_results:
            if name not in arms_tracker:
                arms_tracker.append(name)

        return self.fusion.fuse(
            arm_results=arm_results,
            scope_used="global",
            top_k=top_k,
            detected_days=detected_days,
            only_valid=only_valid,
            as_of=as_of,
            allowed_project_id=None,
        )

    def _hydrate_hits(self, hits: list[RetrievalHit], context_lines: int) -> None:
        for hit in hits:
            if not hit.provenance:
                continue
            hit.hydrated_snippets = [
                {
                    "source_path": p.source_path,
                    "start_line": p.start_line,
                    "end_line": p.end_line,
                    "raw_content": self.raw_memory.fetch_detail(p, context_lines=context_lines),
                }
                for p in hit.provenance
            ]
