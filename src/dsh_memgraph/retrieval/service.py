"""L4 RetrievalService: Strictly read-only Grounding -> Arbiter -> Multi-Arm RRF -> Hydration."""

from __future__ import annotations

from typing import Any

from dsh_memgraph.domain.cancellation import NEVER_CANCELLED, CancellationToken
from dsh_memgraph.domain.config import ArbitrationConfig
from dsh_memgraph.domain.events import PipelineKind, StageState
from dsh_memgraph.domain.models import (
    ProvenancePointer,
    QueryContext,
    QueryResult,
    QueryStrategy,
    RetrievalHit,
)
from dsh_memgraph.domain.ports import (
    EmbeddingPort,
    ExecutionObserverPort,
    GraphScopePort,
    GraphStorePort,
    LLMPort,
    NullExecutionObserver,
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
        observer: ExecutionObserverPort | None = None,
    ) -> None:
        self.config = config
        self.graph_store = graph_store
        self.summary_store = summary_store
        self.raw_memory = raw_memory
        self.observer = observer or NullExecutionObserver()
        self.grounder = ContextGrounder(scope_port, graph_store)
        self.arbiter = TwoStageArbiter(config, llm=llm)
        self.ppr_arm = GraphPPRArm(scope_port, config)
        self.fts_arm = LexicalFTSArm(search_index)
        self.vec_arm = SemanticVectorArm(search_index, embedding_port=embedding_port)
        self.fusion = RRFFusionEngine(config, graph_store, search_index=search_index)

    def query(self, ctx: QueryContext) -> QueryResult:
        run_id = self.observer.active_run_id(PipelineKind.QUERY)
        token = ctx.cancel_token or NEVER_CANCELLED

        token.raise_if_cancelled("q_grounding", policy="immediate_abort")
        self.observer.update_stage(run_id, "q_grounding", StageState.RUNNING, summary=f"解析 cwd={ctx.cwd or '无'}")
        resolved = self.grounder.ground(ctx)
        self.observer.update_stage(
            run_id,
            "q_grounding",
            StageState.DONE,
            summary=f"项目={resolved.active_project_name or '全局'} | 日期={resolved.detected_days or '无'}",
            metrics={
                "anchor_project_id": resolved.anchor_project_id,
                "anchor_dir_id": resolved.anchor_dir_id,
                "detected_days": resolved.detected_days,
                "include_invalidated": resolved.include_invalidated,
            },
        )

        token.raise_if_cancelled("q_arbiter", policy="immediate_abort")
        self.observer.update_stage(run_id, "q_arbiter", StageState.RUNNING, summary="正在判定 LOCAL / GLOBAL / HYBRID")
        plan = self.arbiter.plan(ctx, resolved)
        decision = plan.decision
        self.observer.update_stage(
            run_id,
            "q_arbiter",
            StageState.DONE,
            summary=f"策略={decision.strategy.value} ({decision.stage}, views={','.join(decision.active_views)})",
            metrics={
                "strategy": decision.strategy.value,
                "stage": decision.stage,
                "confidence": decision.confidence,
                "active_views": list(decision.active_views),
                "token_budget": decision.token_budget,
                "reasons": list(decision.reasons),
            },
        )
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
                active_views=decision.active_views,
                run_id=run_id,
                token=token,
            )
            self.observer.update_stage(run_id, "q_escalate", StageState.SKIPPED, summary="直走 LOCAL，无需升级门控")
        elif decision.strategy == QueryStrategy.GLOBAL:
            hits = self._execute_global(
                query=ctx.query,
                detected_days=decision.detected_days,
                only_valid=only_valid,
                as_of=decision.as_of,
                top_k=plan.top_k,
                arms_tracker=decision.arms_used,
                active_views=decision.active_views,
                run_id=run_id,
                token=token,
            )
            self.observer.update_stage(run_id, "q_escalate", StageState.SKIPPED, summary="直走 GLOBAL，无需升级门控")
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
                active_views=decision.active_views,
                run_id=run_id,
                token=token,
            )
            token.raise_if_cancelled("q_escalate", policy="immediate_abort")
            self.observer.update_stage(run_id, "q_escalate", StageState.RUNNING, summary="评估局部召回充分性")
            if self.fusion.should_escalate(local_hits):
                decision.escalated_to_global = True
                top_score = local_hits[0].score if local_hits else 0.0
                decision.reasons.append(
                    f"Escalated to GLOBAL (local_hits={len(local_hits)}, top_score={top_score:.4f})"
                )
                self.observer.update_stage(
                    run_id,
                    "q_escalate",
                    StageState.ESCALATED,
                    summary=f"局部不足 (hits={len(local_hits)}, score={top_score:.4f}) -> 升级 GLOBAL",
                    metrics={"local_hits": len(local_hits), "top_local_score": round(top_score, 4), "escalated": True},
                )
                global_hits = self._execute_global(
                    query=ctx.query,
                    detected_days=decision.detected_days,
                    only_valid=only_valid,
                    as_of=decision.as_of,
                    top_k=plan.top_k,
                    arms_tracker=decision.arms_used,
                    active_views=decision.active_views,
                    run_id=run_id,
                    token=token,
                )
                hits = self.fusion.merge_hits(local_hits, global_hits, plan.top_k)
            else:
                hits = local_hits
                self.observer.update_stage(
                    run_id,
                    "q_escalate",
                    StageState.DONE,
                    summary=f"局部命中充分 (hits={len(local_hits)})，保持 LOCAL",
                    metrics={"local_hits": len(local_hits), "escalated": False},
                )

        # CRAG post-retrieval corrective gate: widen restricted views on ambiguous recall
        verdict = self.fusion.evaluate_crag(ctx.query, hits, decision.detected_days)
        if verdict == "ambiguous" and len(decision.active_views) < 4 and not decision.detected_days:
            all_views = ["spatial", "temporal", "causal", "semantic"]
            decision.active_views = all_views
            decision.reasons.append("CRAG ambiguous: widened MAGMA views to all 4 orthogonal graphs")
            if decision.strategy == QueryStrategy.LOCAL:
                widened = self._execute_local(
                    query=ctx.query,
                    project_id=decision.anchor_project_id,
                    dir_id=decision.anchor_dir_id,
                    detected_days=decision.detected_days,
                    only_valid=only_valid,
                    as_of=decision.as_of,
                    top_k=plan.top_k,
                    arms_tracker=decision.arms_used,
                    active_views=all_views,
                    run_id=run_id,
                    token=token,
                )
            else:
                widened = self._execute_global(
                    query=ctx.query,
                    detected_days=decision.detected_days,
                    only_valid=only_valid,
                    as_of=decision.as_of,
                    top_k=plan.top_k,
                    arms_tracker=decision.arms_used,
                    active_views=all_views,
                    run_id=run_id,
                    token=token,
                )
            hits = self.fusion.merge_hits(hits, widened, plan.top_k)
            verdict = self.fusion.evaluate_crag(ctx.query, hits, decision.detected_days)
        decision.crag_verdict = verdict

        if plan.hydrate:
            token.raise_if_cancelled("q_hydrate", policy="immediate_abort")
            self.observer.update_stage(run_id, "q_hydrate", StageState.RUNNING, summary="按指针回查 dsh 原始记忆")
            self._hydrate_hits(hits, context_lines=plan.hydrate_context_lines, token=token)
            hydrated_cnt = sum(len(h.hydrated_snippets) for h in hits)
            self.observer.update_stage(
                run_id,
                "q_hydrate",
                StageState.DONE,
                summary=f"已水合 {hydrated_cnt} 段原文切片",
                metrics={"hydrated_snippets": hydrated_cnt},
            )
        else:
            self.observer.update_stage(run_id, "q_hydrate", StageState.SKIPPED, summary="未开启 hydrate，返回轻量摘要+溯源指针")

        if decision.detected_days and not hits:
            decision.reasons.append(
                f"Strict temporal filter active: no records found for {decision.detected_days}"
            )

        token.raise_if_cancelled("q_output", policy="immediate_abort")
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
        active_views: list[str] | None = None,
        run_id: str | None = None,
        token: CancellationToken = NEVER_CANCELLED,
    ) -> list[RetrievalHit]:
        token.raise_if_cancelled("q_arm_ppr", policy="immediate_abort")
        self.observer.update_stage(run_id, "q_arm_ppr", StageState.RUNNING, summary="局部子图 PPR 遍历")
        ppr_hits = self.ppr_arm.recall_local(
            query=query,
            project_id=project_id,
            dir_id=dir_id,
            detected_days=detected_days,
            only_valid=only_valid,
            as_of=as_of,
            top_k=max(top_k * 2, 16),
            active_views=active_views,
        )
        self.observer.update_stage(
            run_id, "q_arm_ppr", StageState.DONE, summary=f"[LOCAL] 命中 {len(ppr_hits)} 个节点", metrics={"local_ppr_hits": len(ppr_hits)}
        )

        token.raise_if_cancelled("q_arm_fts", policy="immediate_abort")
        self.observer.update_stage(run_id, "q_arm_fts", StageState.RUNNING, summary="项目内 FTS5 BM25 检索")
        fts_hits = self.fts_arm.recall(
            query=query,
            top_k=max(top_k * 2, 16),
            project_id=project_id,
            days=detected_days or None,
        )
        self.observer.update_stage(
            run_id, "q_arm_fts", StageState.DONE, summary=f"[LOCAL] 命中 {len(fts_hits)} 条", metrics={"local_fts_hits": len(fts_hits)}
        )

        arm_results = {"graph_ppr_local": ppr_hits, "fts5_local": fts_hits}
        if self.vec_arm.is_ready():
            token.raise_if_cancelled("q_arm_vec", policy="immediate_abort")
            self.observer.update_stage(run_id, "q_arm_vec", StageState.RUNNING, summary="项目内向量相似度检索")
            vec_hits = self.vec_arm.recall(
                query=query,
                top_k=max(top_k * 2, 16),
                project_id=project_id,
                days=detected_days or None,
            )
            arm_results["vector_local"] = vec_hits
            self.observer.update_stage(
                run_id, "q_arm_vec", StageState.DONE, summary=f"[LOCAL] 命中 {len(vec_hits)} 条", metrics={"local_vec_hits": len(vec_hits)}
            )
        else:
            self.observer.update_stage(run_id, "q_arm_vec", StageState.SKIPPED, summary="未启用 Embedding，自动降级两路 RRF")

        for name in arm_results:
            if name not in arms_tracker:
                arms_tracker.append(name)

        token.raise_if_cancelled("q_fusion", policy="immediate_abort")
        self.observer.update_stage(run_id, "q_fusion", StageState.RUNNING, summary="局部多路 RRF 融合重排")
        fused = self.fusion.fuse(
            arm_results=arm_results,
            scope_used="local",
            top_k=top_k,
            detected_days=detected_days,
            only_valid=only_valid,
            as_of=as_of,
            allowed_project_id=project_id,
            query=query,
        )
        self.observer.update_stage(
            run_id,
            "q_fusion",
            StageState.DONE,
            summary=f"[LOCAL] 融合输出 {len(fused)} 条 (top={fused[0].score:.4f})" if fused else "[LOCAL] 融合输出 0 条",
            metrics={"local_fused_hits": len(fused)},
        )
        return fused

    def _execute_global(
        self,
        query: str,
        detected_days: list[str],
        only_valid: bool,
        as_of: str | None,
        top_k: int,
        arms_tracker: list[str],
        active_views: list[str] | None = None,
        run_id: str | None = None,
        token: CancellationToken = NEVER_CANCELLED,
    ) -> list[RetrievalHit]:
        token.raise_if_cancelled("q_arm_ppr", policy="immediate_abort")
        self.observer.update_stage(run_id, "q_arm_ppr", StageState.RUNNING, summary="全局图谱多跳 PPR 扩散")
        ppr_hits = self.ppr_arm.recall_global(
            query=query,
            detected_days=detected_days,
            only_valid=only_valid,
            as_of=as_of,
            top_k=max(top_k * 2, 20),
            active_views=active_views,
        )
        self.observer.update_stage(
            run_id, "q_arm_ppr", StageState.DONE, summary=f"[GLOBAL] 命中 {len(ppr_hits)} 个节点", metrics={"global_ppr_hits": len(ppr_hits)}
        )

        token.raise_if_cancelled("q_arm_fts", policy="immediate_abort")
        self.observer.update_stage(run_id, "q_arm_fts", StageState.RUNNING, summary="全局 FTS5 BM25 检索")
        fts_hits = self.fts_arm.recall(
            query=query,
            top_k=max(top_k * 2, 20),
            project_id=None,
            days=detected_days or None,
        )
        self.observer.update_stage(
            run_id, "q_arm_fts", StageState.DONE, summary=f"[GLOBAL] 命中 {len(fts_hits)} 条", metrics={"global_fts_hits": len(fts_hits)}
        )

        arm_results = {"graph_ppr_global": ppr_hits, "fts5_global": fts_hits}
        if self.vec_arm.is_ready():
            token.raise_if_cancelled("q_arm_vec", policy="immediate_abort")
            self.observer.update_stage(run_id, "q_arm_vec", StageState.RUNNING, summary="全局向量语义检索")
            vec_hits = self.vec_arm.recall(
                query=query,
                top_k=max(top_k * 2, 20),
                project_id=None,
                days=detected_days or None,
            )
            arm_results["vector_global"] = vec_hits
            self.observer.update_stage(
                run_id, "q_arm_vec", StageState.DONE, summary=f"[GLOBAL] 命中 {len(vec_hits)} 条", metrics={"global_vec_hits": len(vec_hits)}
            )
        else:
            self.observer.update_stage(run_id, "q_arm_vec", StageState.SKIPPED, summary="未启用 Embedding，自动降级两路 RRF")

        for name in arm_results:
            if name not in arms_tracker:
                arms_tracker.append(name)

        token.raise_if_cancelled("q_fusion", policy="immediate_abort")
        self.observer.update_stage(run_id, "q_fusion", StageState.RUNNING, summary="全局多路 RRF 融合重排")
        fused = self.fusion.fuse(
            arm_results=arm_results,
            scope_used="global",
            top_k=top_k,
            detected_days=detected_days,
            only_valid=only_valid,
            as_of=as_of,
            allowed_project_id=None,
            query=query,
        )
        self.observer.update_stage(
            run_id,
            "q_fusion",
            StageState.DONE,
            summary=f"[GLOBAL] 融合输出 {len(fused)} 条 (top={fused[0].score:.4f})" if fused else "[GLOBAL] 融合输出 0 条",
            metrics={"global_fused_hits": len(fused)},
        )
        return fused

    def _hydrate_hits(
        self,
        hits: list[RetrievalHit],
        context_lines: int,
        token: CancellationToken = NEVER_CANCELLED,
    ) -> None:
        for hit in hits:
            token.raise_if_cancelled("q_hydrate", policy="immediate_abort")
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
