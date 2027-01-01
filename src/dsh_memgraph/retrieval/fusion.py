"""L4 Stage 3: Reciprocal Rank Fusion (RRF), time-decay reranking, and escalation gating."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import date

from dsh_memgraph.domain.config import ArbitrationConfig
from dsh_memgraph.domain.models import (
    GraphNode,
    NodeType,
    RetrievalHit,
    TemporalGraphEdge,
)
from dsh_memgraph.domain.ports import GraphStorePort, SearchHit, SearchIndexPort

_DIV_TOKEN_RE = re.compile(r"[a-z0-9_.-]{2,}|[\u4e00-\u9fff]{2,}")


def _diversity_tokens(text: str) -> set[str]:
    low = (text or "").lower()
    out: set[str] = set()
    for m in _DIV_TOKEN_RE.findall(low):
        if m[0] >= "\u4e00" and len(m) > 2:
            for i in range(len(m) - 1):
                out.add(m[i : i + 2])
        else:
            out.add(m)
    return out


class RRFFusionEngine:
    """Combines ranked candidate lists from heterogeneous retrieval arms via RRF + Late Interaction + SYNAPSE MMR."""

    SOURCE_ORIGIN_PRIORS: dict[str, float] = {
        "user_fact": 1.20,
        "workspace_activity": 1.12,
        "tool_log": 0.85,
        "agent_output": 0.55,
    }

    def __init__(
        self,
        config: ArbitrationConfig,
        graph_store: GraphStorePort,
        search_index: SearchIndexPort | None = None,
    ) -> None:
        self.config = config
        self.graph_store = graph_store
        self.search_index = search_index

    def fuse(
        self,
        arm_results: dict[str, list[SearchHit]],
        scope_used: str,
        top_k: int,
        detected_days: list[str],
        only_valid: bool = True,
        as_of: str | None = None,
        allowed_project_id: str | None = None,
        query: str = "",
    ) -> list[RetrievalHit]:
        rrf_scores: dict[str, float] = defaultdict(float)
        arm_ranks: dict[str, dict[str, int]] = defaultdict(dict)

        for arm_name, hits in arm_results.items():
            w = self._arm_weight(arm_name)
            for rank, hit in enumerate(hits, start=1):
                rrf_scores[hit.node_id] += w / (self.config.rrf_k + rank)
                arm_ranks[hit.node_id][arm_name] = rank

        if not rrf_scores:
            return []

        today = date.today()
        day_set = set(detected_days)
        # Bound candidate hydration to O(top_k) point lookups instead of scanning the full graph
        max_candidates = max(top_k * 4, 64)
        top_candidates = sorted(rrf_scores.items(), key=lambda kv: (-kv[1], kv[0]))[:max_candidates]
        maxsim_scores: dict[str, float] = {}
        if query and self.search_index is not None:
            try:
                maxsim_scores = self.search_index.rerank_late_interaction(
                    query, [nid for nid, _ in top_candidates]
                )
            except Exception:
                maxsim_scores = {}
        node_cache: dict[str, GraphNode | None] = {}

        def _get_node(node_id: str) -> GraphNode | None:
            if node_id not in node_cache:
                node_cache[node_id] = self.graph_store.get_node(node_id)
            return node_cache[node_id]

        ranked: list[RetrievalHit] = []
        for nid, base_rrf in top_candidates:
            node = _get_node(nid)
            if node is None:
                continue
            if node.node_type == NodeType.WORKSPACE:
                continue
            # Never surface empty Day placeholder nodes with 0 substantive events
            if node.node_type == NodeType.DAY and int(node.properties.get("event_count", 0)) == 0:
                continue
            # Hard temporal window constraint: when the user asks for specific day(s),
            # never leak out-of-window events or undated nodes into the results.
            if day_set and node.day not in day_set:
                continue
            # Double-enforce strict local scope boundary if allowed_project_id is set
            if allowed_project_id is not None:
                if node.node_type == NodeType.EVENT and node.project_id and node.project_id != allowed_project_id:
                    continue
                if node.node_type == NodeType.PROJECT and node.node_id != allowed_project_id:
                    continue

            source_origin = str(node.properties.get("source_origin")) if node.properties.get("source_origin") else None
            event_kind = str(node.properties.get("event_kind")) if node.properties.get("event_kind") else None
            confidence = float(node.properties["confidence"]) if "confidence" in node.properties else None

            # Drop severely decayed / low-confidence agent chatter when not querying a specific day window
            if (
                node.node_type == NodeType.EVENT
                and source_origin == "agent_output"
                and confidence is not None
                and confidence < 0.50
                and not day_set
            ):
                continue

            importance = node.importance_score
            decay = self._time_decay(node.day, today, source_origin=source_origin, event_kind=event_kind)
            day_boost = 1.35 if (node.day and node.day in day_set) else 1.0
            is_structural_query = bool(
                re.search(r"目录|文件夹|路径|文件结构|仓库结构|directory|folder|path|tree|layout", query, re.IGNORECASE)
            )
            type_prior = {
                NodeType.PROCEDURAL: 1.22,
                NodeType.EVENT: 1.28,
                NodeType.FORESIGHT: 1.08,
                NodeType.COMMUNITY: 1.06,
                NodeType.DAY: 0.98,
                NodeType.PROJECT: 0.94 if is_structural_query else 0.78,
                NodeType.DIRECTORY: 0.85 if is_structural_query else 0.38,
                NodeType.ENTITY: 0.70,
            }.get(node.node_type, 0.85)
            decision_boost = (
                1.15
                if node.node_type == NodeType.EVENT
                and (node.properties.get("decisions") or node.properties.get("fact_claims"))
                else 1.0
            )
            source_prior = (
                self.SOURCE_ORIGIN_PRIORS.get(source_origin, 1.0)
                if node.node_type == NodeType.EVENT and source_origin
                else 1.0
            )
            late_boost = 1.0 + 0.25 * float(maxsim_scores.get(nid, 0.0))

            final_score = base_rrf * type_prior * decision_boost * source_prior * (0.75 + 0.25 * importance) * decay * day_boost * late_boost

            incident_edges = self.graph_store.list_edges(node_id=nid, only_valid=only_valid, as_of=as_of)
            is_skeleton_project = (
                node.node_type == NodeType.PROJECT
                and not is_structural_query
                and not any(
                    (e.source_id.startswith("evt:") or e.target_id.startswith("evt:"))
                    for e in incident_edges
                )
            )
            if is_skeleton_project:
                final_score *= 0.45

            related_nodes = []
            for edge in incident_edges[:10]:
                nb_id = edge.target_id if edge.source_id == nid else edge.source_id
                nb = _get_node(nb_id)
                if nb is None:
                    continue
                item = {
                    "node_id": nb_id,
                    "node_type": nb.node_type.value,
                    "label": nb.label,
                    "edge_type": edge.edge_type.value,
                }
                if edge.claim_predicate:
                    item["predicate"] = edge.claim_predicate
                    item["valid_at"] = edge.valid_at
                    item["invalid_at"] = edge.invalid_at
                related_nodes.append(item)

            ranked.append(
                RetrievalHit(
                    node_id=nid,
                    node_type=node.node_type.value,
                    title=node.label,
                    summary=node.summary_text,
                    score=final_score,
                    scope_used=scope_used,
                    day=node.day,
                    occurred_at=str(node.properties.get("occurred_at")) if node.properties.get("occurred_at") else None,
                    event_kind=event_kind,
                    memory_layer=str(node.properties.get("memory_layer")) if node.properties.get("memory_layer") else None,
                    source_origin=source_origin,
                    source_turns=int(node.properties["source_turns"]) if "source_turns" in node.properties else None,
                    confidence=confidence,
                    arm_ranks=dict(arm_ranks[nid]),
                    decisions=[str(d) for d in node.properties.get("decisions", []) if str(d).strip()],
                    pitfalls=[str(p) for p in node.properties.get("pitfalls", []) if str(p).strip()],
                    process_steps=[str(s) for s in node.properties.get("process_steps", []) if str(s).strip()],
                    foresight_items=[str(f) for f in node.properties.get("foresight_items", []) if str(f).strip()],
                    related_paths=node.related_paths_list,
                    related_nodes=related_nodes,
                    provenance=node.provenance_list,
                )
            )

        ranked.sort(key=lambda h: (-h.score, h.node_id))
        is_structural_query = bool(
            re.search(r"目录|文件夹|路径|文件结构|仓库结构|directory|folder|path|tree|layout", query, re.IGNORECASE)
        )
        return self._apply_lateral_inhibition_mmr(ranked, top_k=top_k, cap_skeleton=not is_structural_query)

    @staticmethod
    def _apply_lateral_inhibition_mmr(
        hits: list[RetrievalHit], top_k: int, *, cap_skeleton: bool = True
    ) -> list[RetrievalHit]:
        """SYNAPSE Lateral Inhibition / MMR: suppress near-duplicate event echoes and cap skeleton directory noise."""
        if len(hits) <= 2:
            return hits[:top_k]
        non_skeleton_count = sum(
            1
            for h in hits
            if h.node_type in {NodeType.EVENT.value, NodeType.PROCEDURAL.value, NodeType.COMMUNITY.value, NodeType.DAY.value}
        )
        max_dirs = 1 if (cap_skeleton and non_skeleton_count >= 2) else top_k
        selected: list[RetrievalHit] = []
        demoted: list[RetrievalHit] = []
        seen_sigs: list[set[str]] = []
        dir_count = 0
        for h in hits:
            if h.node_type == NodeType.DIRECTORY.value:
                if dir_count >= max_dirs:
                    demoted.append(h)
                    continue
                dir_count += 1
                selected.append(h)
            elif h.node_type in {NodeType.EVENT.value, NodeType.PROCEDURAL.value}:
                sig = _diversity_tokens(f"{h.title} {h.summary[:140]}")
                duplicate = False
                if len(sig) >= 3:
                    for prev in seen_sigs:
                        union = len(sig | prev)
                        if union and (len(sig & prev) / union) >= 0.72:
                            duplicate = True
                            break
                if duplicate:
                    h.score = round(h.score * 0.65, 5)
                    demoted.append(h)
                else:
                    seen_sigs.append(sig)
                    selected.append(h)
            else:
                selected.append(h)
        combined = selected + demoted
        return combined[:top_k]

    def evaluate_crag(
        self,
        query: str,
        hits: list[RetrievalHit],
        detected_days: list[str],
    ) -> str:
        """CRAG post-retrieval quality gate returning 'correct' | 'ambiguous' | 'incorrect'."""
        if detected_days:
            return "correct" if hits else "incorrect"
        if not hits:
            return "incorrect"
        top = hits[0]
        multi_arm = len(top.arm_ranks) >= 2
        if multi_arm and top.score >= 0.022:
            return "correct"
        if top.score >= 0.032:
            return "correct"
        if self.search_index is not None and query.strip():
            try:
                ms = self.search_index.rerank_late_interaction(query, [h.node_id for h in hits[:3]])
                best_ms = max(ms.values(), default=0.0)
                if best_ms >= 0.45:
                    return "correct"
                if best_ms < 0.12 and top.score < 0.014:
                    return "incorrect"
            except Exception:
                pass
        if top.score < 0.012:
            return "incorrect"
        return "ambiguous"

    def should_escalate(self, local_hits: list[RetrievalHit]) -> bool:
        """Gate deciding whether HYBRID_ESCALATE must promote a weak local recall to GLOBAL."""
        if not local_hits:
            return True
        event_hits = [h for h in local_hits if h.node_type == NodeType.EVENT.value]
        if len(event_hits) == 0:
            return True
        if len(local_hits) < self.config.escalation_min_results:
            return True
        return local_hits[0].score < self.config.escalation_min_score

    @staticmethod
    def merge_hits(
        local_hits: list[RetrievalHit],
        global_hits: list[RetrievalHit],
        top_k: int,
    ) -> list[RetrievalHit]:
        by_id: dict[str, RetrievalHit] = {}
        for h in local_hits:
            by_id[h.node_id] = h
        for h in global_hits:
            existing = by_id.get(h.node_id)
            if existing is None or h.score > existing.score:
                by_id[h.node_id] = h
        return sorted(by_id.values(), key=lambda h: (-h.score, h.node_id))[:top_k]

    def _arm_weight(self, arm_name: str) -> float:
        if "graph" in arm_name:
            return self.config.arm_weight_graph
        if "vector" in arm_name:
            return self.config.arm_weight_vector
        return self.config.arm_weight_fts

    def _time_decay(
        self,
        day_str: str | None,
        today: date,
        source_origin: str | None = None,
        event_kind: str | None = None,
    ) -> float:
        if event_kind in {"preference", "constraint"}:
            return 1.0
        if not day_str:
            return 0.80 if source_origin == "agent_output" else 0.94
        try:
            d = date.fromisoformat(day_str)
            age_days = max(0, (today - d).days)
            if source_origin == "agent_output":
                half_life = max(self.config.half_life_days * 0.25, 3.0)
                return 0.20 + 0.80 * math.pow(0.5, age_days / half_life)
            if source_origin == "tool_log":
                half_life = max(self.config.half_life_days * 0.50, 7.0)
                return 0.40 + 0.60 * math.pow(0.5, age_days / half_life)
            return 0.60 + 0.40 * math.pow(0.5, age_days / max(self.config.half_life_days, 1.0))
        except ValueError:
            return 0.80 if source_origin == "agent_output" else 0.94
