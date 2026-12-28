"""L2C: Time-decay edge reweighting and cold-edge archiving."""

from __future__ import annotations

import math
from datetime import date, datetime, timezone

from dsh_memgraph.domain.models import EdgeType
from dsh_memgraph.domain.ports import GraphStorePort


STRUCTURAL_EDGES = {EdgeType.PARENT_OF, EdgeType.BELONGS_TO, EdgeType.OCCURRED_ON}


def apply_edge_decay_and_archive(
    graph_store: GraphStorePort,
    half_life_days: float = 45.0,
    archive_weight_threshold: float = 0.15,
    reference_day: date | None = None,
) -> tuple[int, int]:
    """Reweight aging associative edges and archive invalidated/cold edges without deleting history."""
    ref = reference_day or date.today()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    edges = graph_store.list_edges(only_valid=False, include_archived=False)

    decayed_count = 0
    archived_count = 0
    for edge in edges:
        if edge.edge_type in STRUCTURAL_EDGES:
            continue

        age_days = _age_in_days(edge.valid_at or edge.created_at, ref)
        factor = math.pow(0.5, age_days / max(half_life_days, 1.0))
        new_weight = round(edge.weight * (0.65 + 0.35 * factor), 4)

        if edge.invalid_at is not None and age_days > half_life_days:
            graph_store.archive_edge(edge.edge_id, expired_at=now_iso)
            archived_count += 1
            continue

        if new_weight < archive_weight_threshold and age_days > half_life_days:
            graph_store.archive_edge(edge.edge_id, expired_at=now_iso)
            archived_count += 1
            continue

        if abs(new_weight - edge.weight) >= 0.01:
            edge.weight = new_weight
            graph_store.upsert_edge(edge)
            decayed_count += 1

    return decayed_count, archived_count


def _age_in_days(iso_str: str | None, ref: date) -> int:
    if not iso_str or len(iso_str) < 10:
        return 0
    try:
        d = date.fromisoformat(iso_str[:10])
        return max(0, (ref - d).days)
    except ValueError:
        return 0
