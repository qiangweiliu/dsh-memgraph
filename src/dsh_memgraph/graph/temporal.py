"""L2A: Bi-temporal fact conflict resolution (Zep/Graphiti inspired non-destructive invalidation)."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from dsh_memgraph.domain.models import (
    EdgeType,
    FactClaim,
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

        # If identical active fact already exists, keep/refresh it
        for edge in existing_active:
            if edge.target_id == target_node_id:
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
            weight=round(0.7 + 0.3 * claim.confidence, 3),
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
            },
        )
        self.graph_store.upsert_edge(edge)
        return edge
