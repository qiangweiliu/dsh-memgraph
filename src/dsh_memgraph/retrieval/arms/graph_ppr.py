"""L4 Recall Arm A: HippoRAG-inspired Personalized PageRank (PPR) over Local or Global Graph."""

from __future__ import annotations

import re
from collections import defaultdict

from dsh_memgraph.domain.config import ArbitrationConfig
from dsh_memgraph.domain.models import GraphNode, NodeType, TemporalGraphEdge
from dsh_memgraph.domain.ports import GraphScopePort, SearchHit


EN_TOKEN_RE = re.compile(r"[a-zA-Z0-9_./:-]{2,}")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")


def _tokenize(text: str) -> set[str]:
    low = text.lower()
    tokens: set[str] = set()
    for m in EN_TOKEN_RE.findall(low):
        tokens.add(m)
        if any(sep in m for sep in ("/", "\\", "-", "_", ".", ":")):
            for part in re.split(r"[/\\\-_.:]+", m):
                if len(part) >= 2:
                    tokens.add(part)
    for run in CJK_RUN_RE.findall(low):
        if len(run) <= 2:
            tokens.add(run)
        else:
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
            if len(run) <= 6:
                tokens.add(run)
    return tokens


class GraphPPRArm:
    """Single-step multi-hop associative recall using weighted Personalized PageRank."""

    def __init__(self, scope_port: GraphScopePort, config: ArbitrationConfig) -> None:
        self.scope_port = scope_port
        self.config = config

    def recall_local(
        self,
        query: str,
        project_id: str | None,
        dir_id: str | None,
        detected_days: list[str],
        only_valid: bool,
        as_of: str | None,
        top_k: int = 20,
        active_views: list[str] | None = None,
    ) -> list[SearchHit]:
        subgraph = self.scope_port.extract_local_subgraph(
            project_id=project_id,
            dir_id=dir_id,
            max_hops=self.config.local_max_hops,
            only_valid=only_valid,
            as_of=as_of,
        )
        if not subgraph.nodes:
            return []
        return self._run_ppr(
            query=query,
            nodes=subgraph.nodes,
            edges=subgraph.edges,
            detected_days=detected_days,
            channel="graph_ppr_local",
            top_k=top_k,
            anchor_distances=subgraph.anchor_distances,
            allowed_types={NodeType.EVENT, NodeType.PROCEDURAL, NodeType.FORESIGHT, NodeType.DIRECTORY, NodeType.PROJECT},
            active_views=active_views,
        )

    def recall_global(
        self,
        query: str,
        detected_days: list[str],
        only_valid: bool,
        as_of: str | None,
        top_k: int = 20,
        active_views: list[str] | None = None,
    ) -> list[SearchHit]:
        global_view = self.scope_port.load_global_graph(only_valid=only_valid, as_of=as_of)
        if not global_view.nodes:
            return []
        return self._run_ppr(
            query=query,
            nodes=global_view.nodes,
            edges=global_view.edges,
            detected_days=detected_days,
            channel="graph_ppr_global",
            top_k=top_k,
            allowed_types={
                NodeType.EVENT,
                NodeType.PROCEDURAL,
                NodeType.FORESIGHT,
                NodeType.COMMUNITY,
                NodeType.DAY,
                NodeType.PROJECT,
                NodeType.DIRECTORY,
            },
            active_views=active_views,
        )

    def _run_ppr(
        self,
        query: str,
        nodes: dict[str, GraphNode],
        edges: list[TemporalGraphEdge],
        detected_days: list[str],
        channel: str,
        top_k: int,
        allowed_types: set[NodeType],
        anchor_distances: dict[str, int] | None = None,
        active_views: list[str] | None = None,
    ) -> list[SearchHit]:
        q_tokens = _tokenize(query)
        day_set = set(detected_days)

        # Build personalization seed vector; under strict day_set, restrict seeds to target days
        # while preserving query-relevance discrimination (0.25 floor + 0.75 * match).
        seeds: dict[str, float] = {}
        for nid, node in nodes.items():
            if day_set:
                if node.day not in day_set:
                    continue
                if node.node_type == NodeType.DAY and int(node.properties.get("event_count", 0)) == 0:
                    continue
                match_score = min(1.0, self._seed_match(query, q_tokens, node))
                seeds[nid] = 0.25 + 0.75 * match_score
                continue
            score = self._seed_match(query, q_tokens, node)
            if score > 0.05:
                seeds[nid] = score

        if not seeds:
            return []

        # Scale safety bound: on very large graphs (>4000 nodes), restrict PPR to a 2-hop
        # neighborhood around the strongest seeds so latency and memory remain bounded.
        max_ppr_nodes = 4000
        active_nodes: set[str] | None = None
        if len(nodes) > max_ppr_nodes:
            top_seed_ids = [
                nid for nid, _ in sorted(seeds.items(), key=lambda kv: (-kv[1], kv[0]))[:64]
            ]
            active_nodes = set(top_seed_ids)
            frontier = set(top_seed_ids)
            for _ in range(2):
                next_frontier: set[str] = set()
                for e in edges:
                    if e.source_id in frontier and e.target_id in nodes and e.target_id not in active_nodes:
                        next_frontier.add(e.target_id)
                    elif e.target_id in frontier and e.source_id in nodes and e.source_id not in active_nodes:
                        next_frontier.add(e.source_id)
                    if len(active_nodes) + len(next_frontier) >= max_ppr_nodes:
                        break
                active_nodes.update(next_frontier)
                frontier = next_frontier
                if not frontier or len(active_nodes) >= max_ppr_nodes:
                    break
            seeds = {nid: val for nid, val in seeds.items() if nid in active_nodes}

        seed_total = sum(seeds.values())
        personalization = {nid: val / seed_total for nid, val in seeds.items()}

        # Build MAGMA view-weighted transition map (bounded to active_nodes when pruned)
        active_view_set = set(active_views) if active_views else None
        adj: dict[str, list[tuple[str, float]]] = defaultdict(list)
        out_weight: dict[str, float] = defaultdict(float)
        for e in edges:
            if e.source_id in nodes and e.target_id in nodes:
                if active_nodes is not None and (e.source_id not in active_nodes or e.target_id not in active_nodes):
                    continue
                w = max(0.05, e.weight)
                if active_view_set is not None and e.graph_view is not None:
                    w *= 1.45 if e.graph_view.value in active_view_set else 0.55
                adj[e.source_id].append((e.target_id, w))
                adj[e.target_id].append((e.source_id, w))
                out_weight[e.source_id] += w
                out_weight[e.target_id] += w

        alpha = self.config.global_ppr_alpha
        ranks = dict(personalization)
        for _ in range(self.config.global_ppr_iterations):
            next_ranks: dict[str, float] = defaultdict(float)
            for nid, p_val in personalization.items():
                next_ranks[nid] += alpha * p_val
            for src, r_val in ranks.items():
                total_w = out_weight.get(src, 0.0)
                if total_w <= 0.0:
                    next_ranks[src] += (1.0 - alpha) * r_val
                    continue
                share = (1.0 - alpha) * r_val / total_w
                for dst, w in adj[src]:
                    next_ranks[dst] += share * w
            ranks = dict(next_ranks)

        hits: list[SearchHit] = []
        for nid, ppr_score in ranks.items():
            node = nodes.get(nid)
            if node is None or node.node_type not in allowed_types:
                continue
            if day_set:
                if node.day not in day_set:
                    continue
                if node.node_type == NodeType.DAY and int(node.properties.get("event_count", 0)) == 0:
                    continue
            if ppr_score < 0.005:
                continue
            # Combine direct seed match + PPR associative mass + optional local anchor proximity
            prox = 0.0
            if anchor_distances and nid in anchor_distances:
                prox = 0.05 / (1 + anchor_distances[nid])
            combined = ppr_score + 0.35 * seeds.get(nid, 0.0) + prox
            hits.append(SearchHit(node_id=nid, score=combined, channel=channel))

        hits.sort(key=lambda h: (-h.score, h.node_id))
        # SYNAPSE Lateral Inhibition: dampen redundant near-duplicate event echoes so distinct hops survive
        inhibited: list[SearchHit] = []
        accepted_sigs: list[set[str]] = []
        for h in hits:
            nd = nodes.get(h.node_id)
            if nd is not None and nd.node_type in {NodeType.EVENT, NodeType.PROCEDURAL}:
                sig = _tokenize(f"{nd.label} {nd.summary_text[:140]}")
                is_echo = False
                if len(sig) >= 3:
                    for prev_sig in accepted_sigs:
                        union = len(sig | prev_sig)
                        if union and (len(sig & prev_sig) / union) >= 0.68:
                            is_echo = True
                            break
                if is_echo:
                    inhibited.append(SearchHit(node_id=h.node_id, score=h.score * 0.60, channel=h.channel))
                else:
                    accepted_sigs.append(sig)
                    inhibited.append(h)
            else:
                inhibited.append(h)
        inhibited.sort(key=lambda h: (-h.score, h.node_id))
        return inhibited[:top_k]

    @staticmethod
    def _seed_match(raw_query: str, q_tokens: set[str], node: GraphNode) -> float:
        doc_text = node.searchable_text
        doc_low = doc_text.lower()
        q_low = raw_query.strip().lower()
        if not q_low:
            return 0.0
        if q_low in doc_low:
            return 1.0
        if not q_tokens:
            return 0.0
        doc_tokens = _tokenize(doc_text)
        overlap = q_tokens & doc_tokens
        if not overlap:
            sub_hits = sum(1 for tok in q_tokens if tok in doc_low)
            return min(0.7, sub_hits / max(len(q_tokens), 1) * 0.65)
        return min(0.95, 0.25 + 0.7 * (len(overlap) / max(len(q_tokens), 1)))
