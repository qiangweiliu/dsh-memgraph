"""L3: GraphStorePort adapter backed by SQLite with bi-temporal edges & entity merging."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator

from dsh_memgraph.adapters.storage.sqlite_bundle import SQLiteBundle, utc_now_iso
from dsh_memgraph.domain.models import (
    CommunitySummary,
    EdgeType,
    GraphNode,
    GraphView,
    NodeType,
    RelationScope,
    TemporalGraphEdge,
    default_graph_view_for_edge,
)
from dsh_memgraph.domain.ports import GraphStorePort


class SQLiteGraphAdapter(GraphStorePort):
    def __init__(self, bundle: SQLiteBundle) -> None:
        self._b = bundle

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Group multi-table graph + search index writes into one atomic BEGIN IMMEDIATE transaction."""
        with self._b.write_transaction():
            yield

    def upsert_node(self, node: GraphNode) -> None:
        now = utc_now_iso()
        node.updated_at = now
        with self._b.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO graph_nodes (
                    node_id, node_type, label, scope, project_id, day, aliases_json, properties_json, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(node_id) DO UPDATE SET
                    node_type = excluded.node_type,
                    label = excluded.label,
                    scope = excluded.scope,
                    project_id = excluded.project_id,
                    day = excluded.day,
                    aliases_json = excluded.aliases_json,
                    properties_json = excluded.properties_json,
                    updated_at = excluded.updated_at
                """,
                (
                    node.node_id,
                    node.node_type.value,
                    node.label,
                    node.scope.value,
                    node.project_id,
                    node.day,
                    json.dumps(node.aliases, ensure_ascii=False),
                    json.dumps(node.properties, ensure_ascii=False),
                    now,
                ),
            )

    def delete_node(self, node_id: str) -> None:
        with self._b.write_transaction() as conn:
            conn.execute("DELETE FROM graph_nodes WHERE node_id = ?", (node_id,))
            conn.execute("DELETE FROM communities WHERE community_id = ?", (node_id,))

    def delete_nodes_by_day_events(self, day: str, keep_event_ids: set[str]) -> list[str]:
        removed: list[str] = []
        with self._b.write_transaction() as conn:
            rows = conn.execute(
                "SELECT node_id FROM graph_nodes WHERE node_type = ? AND day = ?",
                (NodeType.EVENT.value, day),
            ).fetchall()
            for r in rows:
                nid = r["node_id"]
                if nid not in keep_event_ids:
                    conn.execute("DELETE FROM graph_nodes WHERE node_id = ?", (nid,))
                    removed.append(nid)
        return removed

    def get_node(self, node_id: str) -> GraphNode | None:
        with self._b.lock:
            row = self._b.conn.execute(
                "SELECT * FROM graph_nodes WHERE node_id = ?", (node_id,)
            ).fetchone()
            return self._row_to_node(row) if row else None

    def list_nodes(
        self,
        node_type: NodeType | None = None,
        scope: RelationScope | None = None,
        project_id: str | None = None,
        day: str | None = None,
    ) -> list[GraphNode]:
        clauses: list[str] = []
        params: list[Any] = []
        if node_type is not None:
            clauses.append("node_type = ?")
            params.append(node_type.value)
        if scope is not None:
            clauses.append("scope = ?")
            params.append(scope.value)
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        if day is not None:
            clauses.append("day = ?")
            params.append(day)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._b.lock:
            rows = self._b.conn.execute(f"SELECT * FROM graph_nodes {where}", params).fetchall()
            return [self._row_to_node(r) for r in rows]

    def upsert_edge(self, edge: TemporalGraphEdge) -> None:
        now = utc_now_iso()
        edge.created_at = edge.created_at or now
        edge.updated_at = now
        gv = edge.graph_view or default_graph_view_for_edge(edge.edge_type)
        with self._b.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO graph_edges (
                    edge_id, source_id, target_id, edge_type, scope, graph_view, weight, support_count,
                    valid_at, invalid_at, created_at, expired_at, supersedes_edge_id,
                    archived, properties_json, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(edge_id) DO UPDATE SET
                    source_id = excluded.source_id,
                    target_id = excluded.target_id,
                    edge_type = excluded.edge_type,
                    scope = excluded.scope,
                    graph_view = excluded.graph_view,
                    weight = excluded.weight,
                    support_count = excluded.support_count,
                    valid_at = excluded.valid_at,
                    invalid_at = excluded.invalid_at,
                    expired_at = excluded.expired_at,
                    supersedes_edge_id = excluded.supersedes_edge_id,
                    archived = excluded.archived,
                    properties_json = excluded.properties_json,
                    updated_at = excluded.updated_at
                """,
                (
                    edge.edge_id,
                    edge.source_id,
                    edge.target_id,
                    edge.edge_type.value,
                    edge.scope.value,
                    gv.value,
                    edge.weight,
                    int(edge.support_count or 1),
                    edge.valid_at,
                    edge.invalid_at,
                    edge.created_at,
                    edge.expired_at,
                    edge.supersedes_edge_id,
                    1 if edge.archived else 0,
                    json.dumps(edge.properties, ensure_ascii=False),
                    now,
                ),
            )

    def invalidate_edge(self, edge_id: str, invalid_at: str, expired_at: str) -> None:
        with self._b.write_transaction() as conn:
            conn.execute(
                """
                UPDATE graph_edges
                SET invalid_at = ?, expired_at = ?, updated_at = ?
                WHERE edge_id = ?
                """,
                (invalid_at, expired_at, utc_now_iso(), edge_id),
            )

    def archive_edge(self, edge_id: str, expired_at: str) -> None:
        with self._b.write_transaction() as conn:
            conn.execute(
                """
                UPDATE graph_edges
                SET archived = 1, expired_at = COALESCE(expired_at, ?), updated_at = ?
                WHERE edge_id = ?
                """,
                (expired_at, utc_now_iso(), edge_id),
            )

    def delete_edges_for_source(self, source_id: str, edge_types: set[EdgeType] | None = None) -> None:
        with self._b.write_transaction() as conn:
            if edge_types:
                placeholders = ",".join("?" for _ in edge_types)
                conn.execute(
                    f"DELETE FROM graph_edges WHERE source_id = ? AND edge_type IN ({placeholders})",
                    [source_id, *[et.value for et in edge_types]],
                )
            else:
                conn.execute("DELETE FROM graph_edges WHERE source_id = ?", (source_id,))

    def list_edges(
        self,
        node_id: str | None = None,
        scope: RelationScope | None = None,
        edge_type: EdgeType | None = None,
        only_valid: bool = False,
        as_of: str | None = None,
        include_archived: bool = False,
    ) -> list[TemporalGraphEdge]:
        clauses: list[str] = []
        params: list[Any] = []
        if node_id is not None:
            clauses.append("(source_id = ? OR target_id = ?)")
            params.extend([node_id, node_id])
        if scope is not None:
            clauses.append("scope = ?")
            params.append(scope.value)
        if edge_type is not None:
            clauses.append("edge_type = ?")
            params.append(edge_type.value)
        if not include_archived:
            clauses.append("archived = 0")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._b.lock:
            rows = self._b.conn.execute(f"SELECT * FROM graph_edges {where}", params).fetchall()
            edges = [self._row_to_edge(r) for r in rows]
        if only_valid or as_of is not None:
            edges = [e for e in edges if e.is_valid_at(as_of=as_of)]
        return edges

    def save_community(self, community: CommunitySummary) -> None:
        now = utc_now_iso()
        community.updated_at = community.updated_at or now
        with self._b.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO communities (community_id, title, summary, member_node_ids_json, project_ids_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(community_id) DO UPDATE SET
                    title = excluded.title,
                    summary = excluded.summary,
                    member_node_ids_json = excluded.member_node_ids_json,
                    project_ids_json = excluded.project_ids_json,
                    updated_at = excluded.updated_at
                """,
                (
                    community.community_id,
                    community.title,
                    community.summary,
                    json.dumps(community.member_node_ids, ensure_ascii=False),
                    json.dumps(community.project_ids, ensure_ascii=False),
                    community.updated_at,
                ),
            )

    def list_communities(self) -> list[CommunitySummary]:
        with self._b.lock:
            rows = self._b.conn.execute("SELECT * FROM communities ORDER BY updated_at DESC").fetchall()
            return [
                CommunitySummary(
                    community_id=r["community_id"],
                    title=r["title"],
                    summary=r["summary"],
                    member_node_ids=json.loads(r["member_node_ids_json"]),
                    project_ids=json.loads(r["project_ids_json"]),
                    updated_at=r["updated_at"],
                )
                for r in rows
            ]

    def merge_entity_nodes(self, canonical_id: str, duplicate_id: str, merged_aliases: list[str]) -> None:
        now = utc_now_iso()
        with self._b.write_transaction() as conn:
            conn.execute(
                "UPDATE graph_nodes SET aliases_json = ?, updated_at = ? WHERE node_id = ?",
                (json.dumps(merged_aliases, ensure_ascii=False), now, canonical_id),
            )
            # Re-point incident edges from duplicate_id to canonical_id, avoiding self-loops
            conn.execute(
                "UPDATE graph_edges SET source_id = ?, updated_at = ? WHERE source_id = ? AND target_id != ?",
                (canonical_id, now, duplicate_id, canonical_id),
            )
            conn.execute(
                "UPDATE graph_edges SET target_id = ?, updated_at = ? WHERE target_id = ? AND source_id != ?",
                (canonical_id, now, duplicate_id, canonical_id),
            )
            conn.execute("DELETE FROM graph_nodes WHERE node_id = ?", (duplicate_id,))

    def get_stats(self) -> dict[str, Any]:
        with self._b.lock:
            node_counts = {
                r["node_type"]: r["cnt"]
                for r in self._b.conn.execute(
                    "SELECT node_type, COUNT(*) AS cnt FROM graph_nodes GROUP BY node_type"
                ).fetchall()
            }
            edge_counts = {
                r["edge_type"]: r["cnt"]
                for r in self._b.conn.execute(
                    "SELECT edge_type, COUNT(*) AS cnt FROM graph_edges WHERE archived = 0 GROUP BY edge_type"
                ).fetchall()
            }
            scope_edges = {
                r["scope"]: r["cnt"]
                for r in self._b.conn.execute(
                    "SELECT scope, COUNT(*) AS cnt FROM graph_edges WHERE archived = 0 GROUP BY scope"
                ).fetchall()
            }
            invalidated_edges = self._b.conn.execute(
                "SELECT COUNT(*) FROM graph_edges WHERE invalid_at IS NOT NULL"
            ).fetchone()[0]
            archived_edges = self._b.conn.execute(
                "SELECT COUNT(*) FROM graph_edges WHERE archived = 1"
            ).fetchone()[0]
            day_count = self._b.conn.execute("SELECT COUNT(*) FROM day_summaries").fetchone()[0]
            event_count = self._b.conn.execute("SELECT COUNT(*) FROM memory_events").fetchone()[0]
            dir_count = self._b.conn.execute(
                "SELECT COUNT(*) FROM directories WHERE exists_flag = 1"
            ).fetchone()[0]
            project_count = self._b.conn.execute(
                "SELECT COUNT(*) FROM directories WHERE exists_flag = 1 AND is_project = 1"
            ).fetchone()[0]
            comm_count = self._b.conn.execute("SELECT COUNT(*) FROM communities").fetchone()[0]
            vec_count = self._b.conn.execute("SELECT COUNT(*) FROM search_vectors").fetchone()[0]
            return {
                "day_summaries": day_count,
                "memory_events": event_count,
                "active_directories": dir_count,
                "projects": project_count,
                "communities": comm_count,
                "indexed_vectors": vec_count,
                "fts5_enabled": self._b.fts5_enabled,
                "nodes_total": sum(node_counts.values()),
                "nodes_by_type": node_counts,
                "edges_active_total": sum(edge_counts.values()),
                "edges_by_type": edge_counts,
                "edges_by_scope": scope_edges,
                "edges_invalidated": invalidated_edges,
                "edges_archived": archived_edges,
            }

    @staticmethod
    def _row_to_node(row: sqlite3.Row) -> GraphNode:
        return GraphNode(
            node_id=row["node_id"],
            node_type=NodeType(row["node_type"]),
            label=row["label"],
            scope=RelationScope(row["scope"]),
            project_id=row["project_id"],
            day=row["day"],
            aliases=json.loads(row["aliases_json"]),
            properties=json.loads(row["properties_json"]),
            updated_at=row["updated_at"],
        )

    def append_event_log(self, op_type: str, entity_id: str, payload: dict[str, Any] | None = None) -> None:
        now = utc_now_iso()
        with self._b.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO memory_event_log (ts, op_type, entity_id, payload_json)
                VALUES (?, ?, ?, ?)
                """,
                (now, str(op_type), str(entity_id), json.dumps(payload or {}, ensure_ascii=False)),
            )
            conn.execute(
                """
                DELETE FROM memory_event_log
                WHERE seq_id NOT IN (
                    SELECT seq_id FROM memory_event_log ORDER BY seq_id DESC LIMIT 1000
                )
                """
            )

    def list_event_log(self, limit: int = 50) -> list[dict[str, Any]]:
        lim = max(1, min(500, int(limit)))
        with self._b.lock:
            rows = self._b.conn.execute(
                "SELECT * FROM memory_event_log ORDER BY seq_id DESC LIMIT ?",
                (lim,),
            ).fetchall()
            return [
                {
                    "seq_id": int(r["seq_id"]),
                    "ts": r["ts"],
                    "op_type": r["op_type"],
                    "entity_id": r["entity_id"],
                    "payload": json.loads(r["payload_json"] or "{}"),
                }
                for r in rows
            ]

    @staticmethod
    def _row_to_edge(row: sqlite3.Row) -> TemporalGraphEdge:
        keys = set(row.keys())
        et = EdgeType(row["edge_type"])
        raw_view = row["graph_view"] if "graph_view" in keys and row["graph_view"] else None
        try:
            gv = GraphView(raw_view) if raw_view else default_graph_view_for_edge(et)
        except ValueError:
            gv = default_graph_view_for_edge(et)
        return TemporalGraphEdge(
            edge_id=row["edge_id"],
            source_id=row["source_id"],
            target_id=row["target_id"],
            edge_type=et,
            scope=RelationScope(row["scope"]),
            graph_view=gv,
            weight=float(row["weight"]),
            support_count=int(row["support_count"] or 1) if "support_count" in keys else 1,
            valid_at=row["valid_at"],
            invalid_at=row["invalid_at"],
            created_at=row["created_at"],
            expired_at=row["expired_at"],
            supersedes_edge_id=row["supersedes_edge_id"],
            archived=bool(row["archived"]),
            properties=json.loads(row["properties_json"]),
            updated_at=row["updated_at"],
        )
