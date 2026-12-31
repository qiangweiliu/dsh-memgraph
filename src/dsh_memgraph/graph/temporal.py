"""L2A: Bi-temporal fact conflict resolution (Zep/Graphiti inspired non-destructive invalidation)."""

from __future__ import annotations

import hashlib
import math
from datetime import datetime, timezone

from dsh_memgraph.domain.models import (
    EdgeType,
    FactClaim,
    GraphView,
    RelationScope,
    TemporalGraphEdge,
)
from dsh_memgraph.domain.ports import GraphStorePort


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TemporalConflictResolver:
    """Upserts bi-temporal FACT_CLAIM edges and non-destructively invalidates superseded claims."""

    def __init__(self, graph_store: GraphStorePort) -> None:
        self.graph_store = graph_store

    def apply_claim(
        self,
        claim: FactClaim,
        source_node_id: str,
        target_node_id: str,
        event_id: str,
        scope: RelationScope,
    ) -> TemporalGraphEdge:
        now = _utc_now_iso()
        valid_at = claim.occurred_at or now
        existing_active = [
            e
            for e in self.graph_store.list_edges(
                node_id=source_node_id,
                edge_type=EdgeType.FACT_CLAIM,
                only_valid=True,
            )
            if e.source_id == source_node_id
            and str(e.properties.get("predicate", "")).lower() == claim.predicate.lower()
        ]

        # Hindsight Evolving Beliefs: if identical active fact recurs from a new event, reinforce support_count
        for edge in existing_active:
            if edge.target_id == target_node_id:
                seen_events = list(edge.properties.get("supporting_event_ids") or [])
                if not seen_events and edge.properties.get("event_id"):
                    seen_events.append(str(edge.properties["event_id"]))
                if event_id and event_id not in seen_events:
                    seen_events.append(event_id)
                    edge.support_count = max(edge.support_count + 1, len(seen_events))
                    base_w = float(edge.properties.get("base_weight", edge.weight))
                    edge.properties["base_weight"] = base_w
                    edge.properties["supporting_event_ids"] = seen_events[-12:]
                    edge.weight = round(min(1.35, base_w + 0.08 * math.log1p(edge.support_count - 1)), 3)
                    self.graph_store.upsert_edge(edge)
                return edge

        superseded_id: str | None = None
        for old_edge in existing_active:
            # Only supersede facts whose valid_at is earlier than or equal to the new claim
            if old_edge.valid_at is None or old_edge.valid_at <= valid_at:
                self.graph_store.invalidate_edge(
                    edge_id=old_edge.edge_id,
                    invalid_at=valid_at,
                    expired_at=now,
                )
                self.graph_store.append_event_log(
                    "fact_invalidated",
                    old_edge.edge_id,
                    {"subject": claim.subject, "predicate": claim.predicate, "new_object": claim.obj, "event_id": event_id},
                )
                superseded_id = old_edge.edge_id
            else:
                # Out-of-order historical backfill: insert as already invalidated at the newer edge's valid_at
                return self._insert_edge(
                    source_node_id=source_node_id,
                    target_node_id=target_node_id,
                    claim=claim,
                    event_id=event_id,
                    scope=scope,
                    valid_at=valid_at,
                    invalid_at=old_edge.valid_at,
                    created_at=now,
                    supersedes_edge_id=None,
                )

        return self._insert_edge(
            source_node_id=source_node_id,
            target_node_id=target_node_id,
            claim=claim,
            event_id=event_id,
            scope=scope,
            valid_at=valid_at,
            invalid_at=None,
            created_at=now,
            supersedes_edge_id=superseded_id,
        )

    def _insert_edge(
        self,
        source_node_id: str,
        target_node_id: str,
        claim: FactClaim,
        event_id: str,
        scope: RelationScope,
        valid_at: str,
        invalid_at: str | None,
        created_at: str,
        supersedes_edge_id: str | None,
    ) -> TemporalGraphEdge:
        digest = hashlib.sha1(
            f"{source_node_id}|{claim.predicate}|{target_node_id}|{valid_at}".encode("utf-8")
        ).hexdigest()[:12]
        edge = TemporalGraphEdge(
            edge_id=f"fact:{digest}",
            source_id=source_node_id,
            target_id=target_node_id,
            edge_type=EdgeType.FACT_CLAIM,
            scope=scope,
            graph_view=GraphView.SEMANTIC,
            weight=round(0.7 + 0.3 * claim.confidence, 3),
            support_count=1,
            valid_at=valid_at,
            invalid_at=invalid_at,
            created_at=created_at,
            expired_at=created_at if invalid_at else None,
            supersedes_edge_id=supersedes_edge_id,
            properties={
                "predicate": claim.predicate,
                "subject": claim.subject,
                "object": claim.obj,
                "event_id": event_id,
                "supporting_event_ids": [event_id] if event_id else [],
            },
        )
        self.graph_store.upsert_edge(edge)
        return edge
