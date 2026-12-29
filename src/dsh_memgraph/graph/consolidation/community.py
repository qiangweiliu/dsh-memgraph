"""L2C: Label-propagation community clustering and high-level community summary generation."""

from __future__ import annotations

import hashlib
import logging
from collections import Counter, defaultdict
from datetime import datetime, timezone

logger = logging.getLogger("dsh_memgraph.community")

from dsh_memgraph.domain.models import (
    CommunitySummary,
    EdgeType,
    GraphNode,
    NodeType,
    RelationScope,
    TemporalGraphEdge,
)
from dsh_memgraph.domain.ports import EmbeddingPort, GraphStorePort, LLMPort, SearchIndexPort, llm_usage_layer
from dsh_memgraph.graph.delta_builder import make_edge_id


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def rebuild_communities(
    graph_store: GraphStorePort,
    search_index: SearchIndexPort,
    min_community_size: int = 2,
    llm: LLMPort | None = None,
    embedding_port: EmbeddingPort | None = None,
) -> int:
    """Detect thematic communities via deterministic label propagation and persist summaries."""
    now = _utc_now_iso()
    cluster_types = {NodeType.EVENT, NodeType.ENTITY, NodeType.PROJECT}
    nodes = {
        n.node_id: n
        for n in graph_store.list_nodes()
        if n.node_type in cluster_types
    }
    if len(nodes) < min_community_size:
        return 0

    edges = [
        e
        for e in graph_store.list_edges(only_valid=True)
        if e.source_id in nodes and e.target_id in nodes
    ]
    adj: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for e in edges:
        adj[e.source_id].append((e.target_id, e.weight))
        adj[e.target_id].append((e.source_id, e.weight))

    # Deterministic weighted label propagation (6 rounds)
    labels: dict[str, str] = {nid: nid for nid in sorted(nodes)}
    for _ in range(6):
        changed = False
        for nid in sorted(nodes):
            neighbors = adj.get(nid)
            if not neighbors:
                continue
            weights: Counter[str] = Counter()
            for nb, w in neighbors:
                weights[labels[nb]] += w
            best_label = sorted(weights.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            if labels[nid] != best_label:
                labels[nid] = best_label
                changed = True
        if not changed:
            break

    clusters: dict[str, list[GraphNode]] = defaultdict(list)
    for nid, lbl in labels.items():
        clusters[lbl].append(nodes[nid])

    # Pre-compute community summaries and optional embeddings OUTSIDE the SQLite write transaction
    prepared: list[tuple[CommunitySummary, GraphNode, list[GraphNode], list[str], list[str], list[float] | None]] = []
    for members in clusters.values():
        events = [m for m in members if m.node_type == NodeType.EVENT]
        if len(members) < min_community_size or not events:
            continue

        member_ids = sorted(m.node_id for m in members)
        digest = hashlib.sha1("|".join(member_ids).encode("utf-8")).hexdigest()[:10]
        comm_id = f"comm:{digest}"
        project_ids = sorted({m.project_id for m in members if m.project_id})
        entity_names = [m.label for m in members if m.node_type == NodeType.ENTITY][:6]
        event_titles = [e.label for e in events[:5]]

        summarized = _summarize_community(entity_names, event_titles, llm=llm)
        if summarized is None:
            continue
        title, summary = summarized
        comm = CommunitySummary(
            community_id=comm_id,
            title=title,
            summary=summary,
            member_node_ids=member_ids,
            project_ids=project_ids,
            updated_at=now,
        )
        comm_node = GraphNode(
            node_id=comm_id,
            node_type=NodeType.COMMUNITY,
            label=title,
            scope=RelationScope.GLOBAL,
            properties={
                "summary": summary,
                "member_count": len(member_ids),
                "entities": entity_names,
                "project_ids": project_ids,
            },
        )
        vec: list[float] | None = None
        if embedding_port is not None and embedding_port.is_available():
            try:
                vecs = embedding_port.embed([f"{title}\n{summary}"])
                if vecs:
                    vec = vecs[0]
            except Exception as exc:
                logger.warning("Community embedding skipped for %s: %s", comm_id, exc)
                vec = None
        prepared.append((comm, comm_node, members, entity_names, event_titles, vec))

    # Atomically clean old communities and persist refreshed communities + nodes + search docs + edges
    old_comm_ids = {n.node_id for n in graph_store.list_nodes(node_type=NodeType.COMMUNITY)}
    old_comm_ids.update(c.community_id for c in graph_store.list_communities())
    created = 0
    with graph_store.atomic():
        for old_id in old_comm_ids:
            graph_store.delete_node(old_id)
            search_index.delete_document(old_id)

        for comm, comm_node, members, entity_names, event_titles, vec in prepared:
            graph_store.save_community(comm)
            graph_store.upsert_node(comm_node)
            search_index.upsert_document(
                node_id=comm.community_id,
                node_type=NodeType.COMMUNITY.value,
                scope=RelationScope.GLOBAL.value,
                project_id=None,
                day=None,
                title=comm.title,
                body=f"{comm.summary} {' '.join(entity_names)} {' '.join(event_titles)}",
                embedding=vec,
            )
            for m in members:
                graph_store.upsert_edge(
                    TemporalGraphEdge(
                        edge_id=make_edge_id(m.node_id, EdgeType.IN_COMMUNITY, comm.community_id),
                        source_id=m.node_id,
                        target_id=comm.community_id,
                        edge_type=EdgeType.IN_COMMUNITY,
                        scope=RelationScope.GLOBAL,
                        weight=0.7,
                        valid_at=now,
                        created_at=now,
                    )
                )
            created += 1

    return created


def _summarize_community(
    entity_names: list[str],
    event_titles: list[str],
    llm: LLMPort | None = None,
) -> tuple[str, str] | None:
    if llm is not None and llm.is_available():
        try:
            with llm_usage_layer("L2C_community"):
                res = llm.complete_json(
                    "你是知识图谱社区归纳模型。判断这组实体和事件是否构成一个有实际意义的连贯主题。"
                    "如果只是零散词偶合，返回 {\"meaningful\": false}；"
                    "如果构成真实主题，用自然语言总结，不要堆砌关键词列表，返回 {\"meaningful\": true, \"title\": str, \"summary\": str}。",
                    {"entities": entity_names, "events": event_titles},
                )
            if res.get("meaningful") is False:
                return None
            if res.get("title") and res.get("summary"):
                return str(res["title"]), str(res["summary"])
        except Exception as exc:
            logger.warning("Community LLM summarization failed, falling back to heuristic: %s", exc)
    topic = " / ".join(entity_names[:3]) if entity_names else "综合主题"
    title = f"主题社区: {topic}"
    summary = f"聚合 {len(event_titles)} 项关联事件（核心关键词：{', '.join(entity_names[:5]) or '无'}）：" + "；".join(event_titles[:3])
    return title, summary
