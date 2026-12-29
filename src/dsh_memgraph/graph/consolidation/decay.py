"""L2C: Source-aware time-decay edge/confidence reweighting, cross-day agent dedup, and cold archiving."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import date, datetime, timezone

from dsh_memgraph.domain.models import EdgeType, GraphNode, NodeType
from dsh_memgraph.domain.ports import GraphStorePort, SearchIndexPort


STRUCTURAL_EDGES = {EdgeType.PARENT_OF, EdgeType.BELONGS_TO, EdgeType.OCCURRED_ON}
STANDING_EVENT_KINDS = {"preference", "constraint"}
TOKEN_RE = re.compile(r"[a-z0-9_]+|[\u4e00-\u9fff]{2,}")


def apply_edge_decay_and_archive(
    graph_store: GraphStorePort,
    half_life_days: float = 45.0,
    archive_weight_threshold: float = 0.15,
    reference_day: date | None = None,
    search_index: SearchIndexPort | None = None,
) -> tuple[int, int]:
    """Reweight aging edges & agent_output confidence, dedup redundant cross-day agent outputs, and cold-archive."""
    ref = reference_day or date.today()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    nodes_by_id: dict[str, GraphNode] = {n.node_id: n for n in graph_store.list_nodes()}

    decayed_count = 0
    archived_count = 0

    # Phase A: Cross-day redundant agent_output deduplication & asymmetric confidence decay
    agent_events = [
        n
        for n in nodes_by_id.values()
        if n.node_type == NodeType.EVENT and str(n.properties.get("source_origin") or "") == "agent_output"
    ]
    # Keep newest copy when two agent_output events carry essentially identical text across days
    # Use an inverted token index prefilter so dedup scales ~O(n) instead of O(n^2)
    agent_events.sort(key=lambda n: (n.day or "", n.node_id), reverse=True)
    kept_signatures: list[set[str]] = []
    token_index: dict[str, list[int]] = defaultdict(list)
    surviving_agent_events: list[GraphNode] = []
    redundant_ids: list[str] = []

    for node in agent_events:
        sig = _similarity_tokens(f"{node.label} {node.summary_text}")
        is_redundant = False
        if len(sig) >= 3:
            candidate_idxs: set[int] = set()
            for tok in sig:
                candidate_idxs.update(token_index.get(tok, ()))
            for idx in candidate_idxs:
                if _jaccard(sig, kept_signatures[idx]) >= 0.78:
                    is_redundant = True
                    break
        if is_redundant:
            redundant_ids.append(node.node_id)
            nodes_by_id.pop(node.node_id, None)
            archived_count += 1
            continue
        if sig:
            new_idx = len(kept_signatures)
            kept_signatures.append(sig)
            for tok in sig:
                token_index[tok].append(new_idx)
        surviving_agent_events.append(node)

    if redundant_ids:
        with graph_store.atomic():
            for rid in redundant_ids:
                graph_store.delete_node(rid)
                if search_index is not None:
                    search_index.delete_document(rid)

    agent_half_life = max(half_life_days / 3.0, 5.0)
    for node in surviving_agent_events:
        if str(node.properties.get("event_kind") or "") in STANDING_EVENT_KINDS:
            continue
        age_days = _age_in_days(node.day or node.updated_at, ref)
        if age_days <= 0:
            continue
        factor = math.pow(0.5, age_days / agent_half_life)
        orig_conf = float(node.properties.get("confidence", 0.65))
        base_conf = float(node.properties.get("base_confidence", orig_conf))
        new_conf = round(max(0.25, base_conf * (0.40 + 0.60 * factor)), 2)
        if abs(new_conf - orig_conf) >= 0.02:
            node.properties["base_confidence"] = base_conf
            node.properties["confidence"] = new_conf
            graph_store.upsert_node(node)
            decayed_count += 1

    # Phase B: Source-aware associative edge weight decay & cold archiving
    edges = graph_store.list_edges(only_valid=False, include_archived=False)
    for edge in edges:
        if edge.edge_type in STRUCTURAL_EDGES:
            continue

        src_node = nodes_by_id.get(edge.source_id)
        dst_node = nodes_by_id.get(edge.target_id)
        if src_node is None or dst_node is None:
            continue

        # Exempt standing preference / constraint edges from decay unless explicitly invalidated
        is_standing = any(
            nd.node_type == NodeType.EVENT and str(nd.properties.get("event_kind") or "") in STANDING_EVENT_KINDS
            for nd in (src_node, dst_node)
        )
        if is_standing and edge.invalid_at is None:
            continue

        edge_origin = _resolve_edge_origin(edge.properties, src_node, dst_node)
        if edge_origin == "agent_output":
            effective_half_life = agent_half_life
            floor_ratio = 0.25
            effective_archive_threshold = max(archive_weight_threshold, 0.22)
        elif edge_origin == "tool_log":
            effective_half_life = max(half_life_days * 0.60, 10.0)
            floor_ratio = 0.45
            effective_archive_threshold = archive_weight_threshold
        else:
            effective_half_life = max(half_life_days, 1.0)
            floor_ratio = 0.65
            effective_archive_threshold = archive_weight_threshold

        age_days = _age_in_days(edge.valid_at or edge.created_at, ref)
        factor = math.pow(0.5, age_days / effective_half_life)
        base_weight = float(edge.properties.get("base_weight", edge.weight))
        new_weight = round(base_weight * (floor_ratio + (1.0 - floor_ratio) * factor), 4)

        if edge.invalid_at is not None and age_days > effective_half_life:
            graph_store.archive_edge(edge.edge_id, expired_at=now_iso)
            archived_count += 1
            continue

        if new_weight < effective_archive_threshold and age_days > effective_half_life:
            graph_store.archive_edge(edge.edge_id, expired_at=now_iso)
            archived_count += 1
            continue

        if abs(new_weight - edge.weight) >= 0.01:
            edge.properties["base_weight"] = base_weight
            edge.weight = new_weight
            graph_store.upsert_edge(edge)
            decayed_count += 1

    return decayed_count, archived_count


def _resolve_edge_origin(edge_props: dict, src_node: GraphNode, dst_node: GraphNode) -> str:
    explicit = str(edge_props.get("source_origin") or "").strip()
    if explicit:
        return explicit
    for nd in (src_node, dst_node):
        if nd.node_type == NodeType.EVENT and nd.properties.get("source_origin"):
            return str(nd.properties["source_origin"]).strip()
    return "user_fact"


def _similarity_tokens(text: str) -> set[str]:
    lowered = text.lower().strip()
    tokens: set[str] = set()
    for match in TOKEN_RE.findall(lowered):
        if len(match) >= 2 and match[0] >= "\u4e00":
            for i in range(len(match) - 1):
                tokens.add(match[i : i + 2])
        elif len(match) >= 2:
            tokens.add(match)
    return tokens


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return (len(a & b) / union) if union else 0.0


def _age_in_days(iso_str: str | None, ref: date) -> int:
    if not iso_str or len(iso_str) < 10:
        return 0
    try:
        d = date.fromisoformat(iso_str[:10])
        return max(0, (ref - d).days)
    except ValueError:
        return 0
