"""L4 Stage 2: Two-Stage Query Arbiter (fast deterministic rules + optional LLMPort semantic router)."""

from __future__ import annotations

from dsh_memgraph.domain.config import ArbitrationConfig
from dsh_memgraph.domain.models import (
    ArbitrationDecision,
    QueryContext,
    QueryPlan,
    QueryStrategy,
    ResolvedContext,
)
from dsh_memgraph.domain.ports import LLMPort, llm_usage_layer


GLOBAL_CUES = (
    "全局", "所有项目", "全部项目", "跨项目", "哪个项目", "哪一个项目", "以前哪个",
    "之前在哪个", "所有目录", "全部目录", "整个系统", "系统目录", "汇总", "时间线", "主题", "社区",
    "all projects", "across projects", "which project", "global", "every project",
    "timeline", "history", "where did i", "find directory", "all directories", "themes",
)

TEMPORAL_CUES = (
    "哪天", "哪一天", "什么时候", "昨天", "前天", "今天", "上周", "本周", "上个月",
    "最近几天", "这周", "按天", "每日",
    "yesterday", "today", "last week", "this week", "which day", "what happened on",
)

LOCAL_CUES = (
    "当前项目", "这个项目", "本项目", "当前目录", "这个目录", "这里", "本模块",
    "当前模块", "当前分支", "局部",
    "this project", "current project", "current directory", "this repo", "here", "local",
)

CAUSAL_CUES = (
    "报错", "失败", "为什么", "根因", "原因", "踩坑", "避坑", "修复", "怎么修", "异常", "超时", "不生效", "解决",
    "bug", "error", "failed", "why", "root cause", "fix", "fixed", "workaround", "pitfall", "crash", "timeout",
)

SPATIAL_CUES = (
    "目录", "文件", "路径", "在哪", "哪里", "代码", "模块", "架构", "结构", "入口", "依赖",
    "directory", "folder", "file", "path", "where", "locate", "tree", "structure", "module",
)


def select_active_views(query: str, detected_days: list[str]) -> list[str]:
    """MAGMA policy-guided orthogonal view selection based on query intent."""
    q_low = (query or "").lower()
    has_causal = any(c in q_low for c in CAUSAL_CUES)
    has_spatial = any(c in q_low for c in SPATIAL_CUES)
    has_temporal = bool(detected_days) or any(c in q_low for c in TEMPORAL_CUES)

    if has_causal and not has_temporal:
        return ["causal", "spatial", "semantic"]
    if has_spatial and not has_temporal and not has_causal:
        return ["spatial", "semantic"]
    if has_temporal and not has_causal and not has_spatial:
        return ["temporal", "semantic"]
    return ["spatial", "temporal", "causal", "semantic"]


def estimate_token_budget(query: str, strategy: QueryStrategy, detected_days: list[str]) -> int:
    """SimpleMem intent-aware context token budget allocation."""
    q_low = (query or "").lower()
    if any(k in q_low for k in ("所有", "全部", "汇总", "盘点", "回顾", "做过什么", "all projects", "overview")):
        return 2600
    if strategy == QueryStrategy.LOCAL and not detected_days:
        return 1400
    if len(detected_days) == 1:
        return 1600
    return 1800


class TwoStageArbiter:
    """Produces a transparent QueryPlan choosing LOCAL, GLOBAL, or HYBRID_ESCALATE."""

    def __init__(self, config: ArbitrationConfig, llm: LLMPort | None = None) -> None:
        self.config = config
        self.llm = llm

    def plan(self, ctx: QueryContext, resolved: ResolvedContext) -> QueryPlan:
        views = select_active_views(resolved.query, resolved.detected_days)
        if ctx.force_strategy is not None:
            decision = ArbitrationDecision(
                strategy=ctx.force_strategy,
                confidence=1.0,
                stage="forced",
                reasons=[f"Caller forced strategy={ctx.force_strategy.value}"],
                anchor_project_id=resolved.anchor_project_id,
                anchor_dir_id=resolved.anchor_dir_id,
                detected_days=resolved.detected_days,
                as_of=resolved.as_of,
                include_invalidated=resolved.include_invalidated,
                active_views=views,
                token_budget=estimate_token_budget(resolved.query, ctx.force_strategy, resolved.detected_days),
            )
            return QueryPlan(
                decision=decision,
                top_k=ctx.top_k,
                hydrate=ctx.hydrate,
                hydrate_context_lines=ctx.hydrate_context_lines,
            )

        decision = self._stage1_rules(resolved)
        if (
            decision.confidence < self.config.rule_confidence_threshold
            and self.config.use_llm_for_ambiguous
            and self.llm is not None
            and self.llm.is_available()
        ):
            refined = self._stage2_llm(resolved, decision)
            if refined is not None:
                decision = refined

        decision.active_views = views
        decision.token_budget = estimate_token_budget(resolved.query, decision.strategy, resolved.detected_days)
        return QueryPlan(
            decision=decision,
            top_k=ctx.top_k,
            hydrate=ctx.hydrate,
            hydrate_context_lines=ctx.hydrate_context_lines,
        )

    @staticmethod
    def _stage1_rules(resolved: ResolvedContext) -> ArbitrationDecision:
        q_low = resolved.query.lower()
        has_local_anchor = bool(resolved.anchor_project_id or resolved.anchor_dir_id)
        global_hits = [c for c in GLOBAL_CUES if c in q_low]
        temporal_hits = [c for c in TEMPORAL_CUES if c in q_low]
        local_hits = [c for c in LOCAL_CUES if c in q_low]

        mentioned_other_projects = [
            name
            for name in resolved.known_project_names
            if len(name) >= 3
            and name.lower() in q_low
            and (not resolved.active_project_name or name.lower() != resolved.active_project_name.lower())
        ]

        base_kwargs = dict(
            anchor_project_id=resolved.anchor_project_id,
            anchor_dir_id=resolved.anchor_dir_id,
            detected_days=resolved.detected_days,
            as_of=resolved.as_of,
            include_invalidated=resolved.include_invalidated,
        )

        if not has_local_anchor:
            reasons = ["No active local project or directory anchor resolved"]
            if resolved.detected_days:
                reasons.append(f"Detected date filter: {resolved.detected_days}")
            return ArbitrationDecision(
                strategy=QueryStrategy.GLOBAL,
                confidence=0.95,
                stage="rule",
                reasons=reasons,
                **base_kwargs,
            )

        if global_hits or mentioned_other_projects:
            reasons: list[str] = []
            if global_hits:
                reasons.append(f"Matched global cues: {global_hits[:3]}")
            if mentioned_other_projects:
                reasons.append(f"References other project(s): {mentioned_other_projects[:3]}")
            return ArbitrationDecision(
                strategy=QueryStrategy.GLOBAL,
                confidence=0.92,
                stage="rule",
                reasons=reasons,
                **base_kwargs,
            )

        if (resolved.detected_days or temporal_hits) and not local_hits:
            return ArbitrationDecision(
                strategy=QueryStrategy.GLOBAL,
                confidence=0.86,
                stage="rule",
                reasons=[
                    f"Temporal lookup detected (days={resolved.detected_days}, cues={temporal_hits[:3]}) without local-only constraint"
                ],
                **base_kwargs,
            )

        if local_hits:
            return ArbitrationDecision(
                strategy=QueryStrategy.LOCAL,
                confidence=0.90,
                stage="rule",
                reasons=[f"Matched local cues {local_hits[:3]} with active local anchor"],
                **base_kwargs,
            )

        if (
            resolved.active_project_name
            and len(resolved.active_project_name) >= 3
            and resolved.active_project_name.lower() in q_low
        ):
            return ArbitrationDecision(
                strategy=QueryStrategy.LOCAL,
                confidence=0.84,
                stage="rule",
                reasons=[f"Query explicitly names active project '{resolved.active_project_name}'"],
                **base_kwargs,
            )

        return ArbitrationDecision(
            strategy=QueryStrategy.HYBRID_ESCALATE,
            confidence=0.60,
            stage="rule",
            reasons=["Ambiguous scope inside tracked workspace; trying LOCAL first with GLOBAL escalation gate"],
            **base_kwargs,
        )

    def _stage2_llm(
        self,
        resolved: ResolvedContext,
        fallback: ArbitrationDecision,
    ) -> ArbitrationDecision | None:
        assert self.llm is not None
        system_prompt = (
            "你是 dsh-memgraph L4 裁决层路由器。根据查询与当前项目锚点决定检索策略："
            "local（仅当前项目局部子图）、global（跨项目/时间轴全局图谱）、"
            "hybrid_escalate（先局部后按需升级全局）。"
            "严格返回 JSON: {\"strategy\": \"local\"|\"global\"|\"hybrid_escalate\", \"confidence\": float, \"reason\": str}"
        )
        try:
            with llm_usage_layer("L4_arbiter"):
                parsed = self.llm.complete_json(
                    system_prompt,
                    {
                        "query": resolved.query,
                        "active_project": resolved.active_project_name,
                        "known_projects": resolved.known_project_names,
                        "detected_days": resolved.detected_days,
                    },
                )
            strategy = QueryStrategy(parsed["strategy"])
            return ArbitrationDecision(
                strategy=strategy,
                confidence=float(parsed.get("confidence", 0.78)),
                stage="llm",
                reasons=[str(parsed.get("reason", "LLM semantic arbitration"))],
                anchor_project_id=fallback.anchor_project_id,
                anchor_dir_id=fallback.anchor_dir_id,
                detected_days=fallback.detected_days,
                as_of=fallback.as_of,
                include_invalidated=fallback.include_invalidated,
            )
        except Exception:
            return None
