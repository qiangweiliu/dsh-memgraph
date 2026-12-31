"""L2A: Online incremental graph builder consuming L1A SummarizationDelta & L1B DirectoryDelta."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from dsh_memgraph.domain.cancellation import NEVER_CANCELLED
from dsh_memgraph.domain.events import DirectoryDelta, SummarizationDelta
from dsh_memgraph.domain.models import (
    DirectoryNode,
    EdgeType,
    GraphNode,
    GraphView,
    MemoryEvent,
    NodeType,
    RelationScope,
    TemporalGraphEdge,
)
from dsh_memgraph.domain.ports import (
    DirectoryStorePort,
    EmbeddingPort,
    GraphStorePort,
    SearchIndexPort,
)
from dsh_memgraph.graph.temporal import TemporalConflictResolver


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_edge_id(source_id: str, edge_type: EdgeType, target_id: str) -> str:
    digest = hashlib.sha1(f"{source_id}|{edge_type.value}|{target_id}".encode("utf-8")).hexdigest()[:12]
    return f"edge:{digest}"


def entity_node_id(name: str) -> str:
    digest = hashlib.sha1(name.strip().lower().encode("utf-8")).hexdigest()[:10]
    return f"ent:{digest}"


def workspace_node_id(root_path: str) -> str:
    digest = hashlib.sha1(root_path.lower().encode("utf-8")).hexdigest()[:10]
    return f"ws:{digest}"


def project_node_id(dir_id: str) -> str:
    return f"proj:{dir_id.split(':', 1)[-1]}"


class OnlineDeltaGraphBuilder:
    """L2A Write-Side Consumer: incrementally updates the bi-temporal graph and search index.

    Strict Boundary:
    - Never reads raw dsh files or walks the OS filesystem.
    - Never performs global clear_graph(); applies idempotent per-delta upserts only.
    - Depends exclusively on L0 Ports (GraphStorePort, DirectoryStorePort, SearchIndexPort, EmbeddingPort).
    """

    def __init__(
        self,
        graph_store: GraphStorePort,
        directory_store: DirectoryStorePort,
        search_index: SearchIndexPort,
        embedding_port: EmbeddingPort | None = None,
    ) -> None:
        self.graph_store = graph_store
        self.directory_store = directory_store
        self.search_index = search_index
        self.embedding_port = embedding_port
        self.temporal = TemporalConflictResolver(graph_store)

    def apply_directory_delta(self, delta: DirectoryDelta) -> dict[str, Any]:
        """Incrementally reconcile directory/project nodes and structural edges atomically."""
        token = delta.cancel_token or NEVER_CANCELLED
        token.raise_if_cancelled("s_graph_delta", policy="atomic_shield_boundary")

        now = _utc_now_iso()
        all_dirs = self.directory_store.list_directories(only_existing=True)
        dir_by_path: dict[str, DirectoryNode] = {d.path: d for d in all_dirs}
        proj_id_by_root: dict[str, str] = {
            d.path: project_node_id(d.dir_id) for d in all_dirs if d.is_project
        }

        with token.shield(), self.graph_store.atomic():
            # Remove disappeared directories from graph and search index
            for removed_id in delta.removed_dir_ids:
                self.graph_store.delete_node(removed_id)
                self.search_index.delete_document(removed_id)
                possible_proj = project_node_id(removed_id)
                if self.graph_store.get_node(possible_proj) is not None:
                    self.graph_store.delete_node(possible_proj)
                    self.search_index.delete_document(possible_proj)

            summary_by_id = {d.dir_id: d.project_summary for d in delta.upserted if d.project_summary}
            files_by_id = {d.dir_id: d.sample_files for d in delta.upserted if d.sample_files}
            briefs_by_id = {d.dir_id: d.file_briefs for d in delta.upserted if d.file_briefs}
            ranks_by_id = {d.dir_id: d.file_ranks for d in delta.upserted if d.file_ranks}
            rules_by_id = {d.dir_id: d.scoped_rules for d in delta.upserted if d.scoped_rules}
            target_dirs = all_dirs if delta.full_sync else delta.upserted
            seen_ws: set[str] = set()

            for entry in target_dirs:
                ws_id = workspace_node_id(entry.root_path)
                if ws_id not in seen_ws:
                    seen_ws.add(ws_id)
                    self.graph_store.upsert_node(
                        GraphNode(
                            node_id=ws_id,
                            node_type=NodeType.WORKSPACE,
                            label=entry.root_path,
                            scope=RelationScope.GLOBAL,
                            properties={"path": entry.root_path},
                        )
                    )

                dir_summary = entry.project_summary or summary_by_id.get(entry.dir_id, "")
                sample_files = entry.sample_files or files_by_id.get(entry.dir_id, [])
                file_briefs = entry.file_briefs or briefs_by_id.get(entry.dir_id, {})
                file_ranks = entry.file_ranks or ranks_by_id.get(entry.dir_id, {})
                scoped_rules = entry.scoped_rules or rules_by_id.get(entry.dir_id, [])
                brief_index_text = " ".join(f"{k} {v}" for k, v in list(file_briefs.items())[:10])

                if entry.is_project:
                    pid = project_node_id(entry.dir_id)
                    proj_id_by_root[entry.path] = pid
                    proj_node = GraphNode(
                        node_id=pid,
                        node_type=NodeType.PROJECT,
                        label=entry.name,
                        scope=RelationScope.GLOBAL,
                        project_id=pid,
                        properties={
                            "path": entry.path,
                            "dir_id": entry.dir_id,
                            "markers": entry.project_markers,
                            "summary": dir_summary,
                            "sample_files": sample_files,
                            "file_briefs": file_briefs,
                            "file_ranks": file_ranks,
                            "scoped_rules": scoped_rules,
                        },
                    )
                    self.graph_store.upsert_node(proj_node)
                    self._index_node(
                        proj_node,
                        body=f"project {entry.name} {entry.path} {dir_summary} {' '.join(entry.project_markers)} {' '.join(sample_files)} {brief_index_text}",
                    )
                    self.graph_store.upsert_edge(
                        TemporalGraphEdge(
                            edge_id=make_edge_id(ws_id, EdgeType.PARENT_OF, pid),
                            source_id=ws_id,
                            target_id=pid,
                            edge_type=EdgeType.PARENT_OF,
                            scope=RelationScope.GLOBAL,
                            weight=1.0,
                            valid_at=now,
                            created_at=now,
                        )
                    )

                pid = proj_id_by_root.get(entry.project_root or "")
                scope = RelationScope.LOCAL if pid else RelationScope.GLOBAL
                dir_node = GraphNode(
                    node_id=entry.dir_id,
                    node_type=NodeType.DIRECTORY,
                    label=entry.name,
                    scope=scope,
                    project_id=pid,
                    properties={
                        "path": entry.path,
                        "root_path": entry.root_path,
                        "is_project": entry.is_project,
                        "project_root": entry.project_root,
                        "role_tag": entry.role_tag,
                        "dir_mtime_ns": entry.dir_mtime_ns,
                        "content_fingerprint": entry.content_fingerprint,
                        "summary": dir_summary,
                        "sample_files": sample_files,
                        "file_briefs": file_briefs,
                        "file_ranks": file_ranks,
                        "scoped_rules": scoped_rules,
                        "depth": entry.depth,
                    },
                )
                self.graph_store.upsert_node(dir_node)
                self._index_node(
                    dir_node,
                    body=f"directory {entry.name} {entry.role_tag} {entry.path} {dir_summary} {' '.join(sample_files)} {brief_index_text}",
                )

                # Refresh structural parent/project edges for this directory
                self.graph_store.delete_edges_for_source(entry.dir_id, {EdgeType.BELONGS_TO})
                if pid:
                    self.graph_store.upsert_edge(
                        TemporalGraphEdge(
                            edge_id=make_edge_id(entry.dir_id, EdgeType.BELONGS_TO, pid),
                            source_id=entry.dir_id,
                            target_id=pid,
                            edge_type=EdgeType.BELONGS_TO,
                            scope=RelationScope.LOCAL,
                            weight=1.0,
                            valid_at=now,
                            created_at=now,
                        )
                    )
                if entry.parent_path and entry.parent_path in dir_by_path:
                    parent_entry = dir_by_path[entry.parent_path]
                    edge_scope = (
                        RelationScope.LOCAL
                        if pid and parent_entry.project_root == entry.project_root
                        else RelationScope.GLOBAL
                    )
                    self.graph_store.upsert_edge(
                        TemporalGraphEdge(
                            edge_id=make_edge_id(parent_entry.dir_id, EdgeType.PARENT_OF, entry.dir_id),
                            source_id=parent_entry.dir_id,
                            target_id=entry.dir_id,
                            edge_type=EdgeType.PARENT_OF,
                            scope=edge_scope,
                            weight=0.9,
                            valid_at=now,
                            created_at=now,
                        )
                    )

        token.raise_if_cancelled("s_graph_delta", policy="atomic_shield_boundary")
        return self.graph_store.get_stats()

    def apply_summarization_delta(self, delta: SummarizationDelta) -> dict[str, Any]:
        """Incrementally update Day, Event, Entity nodes, temporal claims, and search indices.

        Each DaySummary commits inside a shielded atomic SQLite transaction so an interruption
        mid-day never produces torn nodes/edges/FTS5 indices; cancellation takes effect cleanly
        at the boundary between days (with upstream watermarks still un-advanced for auto-resume).
        """
        if not delta.updated_days:
            return self.graph_store.get_stats()

        token = delta.cancel_token or NEVER_CANCELLED
        now = _utc_now_iso()
        directories = self.directory_store.list_directories(only_existing=True)
        proj_id_by_root: dict[str, str] = {
            d.path: project_node_id(d.dir_id) for d in directories if d.is_project
        }
        proj_id_by_name: dict[str, str] = {
            d.name.lower(): project_node_id(d.dir_id) for d in directories if d.is_project
        }

        committed_days: list[str] = []

        for day_summary in delta.updated_days:
            token.raise_if_cancelled(
                "s_graph_delta",
                policy="atomic_shield_boundary",
                partial_result={"days_committed": list(committed_days)},
            )
            day_touched_entities: set[str] = set()

            with token.shield(), self.graph_store.atomic():
                day_node_id = f"day:{day_summary.day}"
                day_node = GraphNode(
                    node_id=day_node_id,
                    node_type=NodeType.DAY,
                    label=day_summary.day,
                    scope=RelationScope.GLOBAL,
                    day=day_summary.day,
                    properties={
                        "overview": day_summary.overview,
                        "record_count": day_summary.record_count,
                        "event_count": len(day_summary.events),
                        "status": day_summary.status.value,
                        "source_files": day_summary.source_files,
                    },
                )
                self.graph_store.upsert_node(day_node)
                self._index_node(day_node, body=f"{day_summary.day} {day_summary.overview}")

                keep_ids = {ev.event_id for ev in day_summary.events}
                removed_ev_ids = self.graph_store.delete_nodes_by_day_events(day_summary.day, keep_ids)
                for rid in removed_ev_ids:
                    self.search_index.delete_document(rid)

                for ev in day_summary.events:
                    matched_dirs = self._match_event_directories(ev, directories)
                    matched_proj_ids = {
                        proj_id_by_root[d.project_root]
                        for d in matched_dirs
                        if d.project_root and d.project_root in proj_id_by_root
                    }
                    primary_proj_id = next(iter(matched_proj_ids)) if len(matched_proj_ids) == 1 else None
                    ev_scope = RelationScope.LOCAL if primary_proj_id else RelationScope.GLOBAL

                    ev_node = GraphNode(
                        node_id=ev.event_id,
                        node_type=NodeType.EVENT,
                        label=ev.title,
                        scope=ev_scope,
                        project_id=primary_proj_id,
                        day=ev.day,
                        properties={
                            "title": ev.title,
                            "summary": ev.summary,
                            "occurred_at": ev.occurred_at,
                            "importance": ev.importance,
                            "event_kind": ev.event_kind,
                            "memory_layer": ev.memory_layer,
                            "source_origin": ev.source_origin,
                            "mem_cube_scope": ev.mem_cube_scope,
                            "source_turns": ev.source_turns,
                            "confidence": ev.confidence,
                            "support_count": ev.support_count,
                            "contradict_count": ev.contradict_count,
                            "decisions": ev.decisions,
                            "pitfalls": ev.pitfalls,
                            "process_steps": ev.process_steps,
                            "foresight_items": ev.foresight_items,
                            "fact_claims": [c.to_dict() for c in ev.fact_claims],
                            "entities": ev.entities,
                            "related_paths": ev.related_paths,
                            "provenance": [p.to_dict() for p in ev.provenance],
                        },
                    )
                    self.graph_store.upsert_node(ev_node)
                    body = " ".join(
                        [
                            ev.title,
                            ev.summary,
                            " ".join(ev.decisions),
                            " ".join(ev.pitfalls),
                            " ".join(ev.process_steps),
                            " ".join(ev.foresight_items),
                            " ".join(ev.entities),
                            " ".join(ev.related_paths),
                        ]
                    )
                    self._index_node(ev_node, body=body)

                    # Refresh non-temporal attachment edges for this event
                    self.graph_store.delete_edges_for_source(
                        ev.event_id,
                        {EdgeType.OCCURRED_ON, EdgeType.INVOLVES_DIR, EdgeType.BELONGS_TO, EdgeType.MENTIONS, EdgeType.FOLLOWS_UP},
                    )

                    # EverMemOS Foresight: materialize pending future intentions/reminders as first-class nodes
                    for f_idx, f_text in enumerate(ev.foresight_items[:4]):
                        fid = f"fsg:{hashlib.sha1(f'{ev.event_id}:{f_idx}:{f_text}'.encode('utf-8')).hexdigest()[:10]}"
                        f_node = GraphNode(
                            node_id=fid,
                            node_type=NodeType.FORESIGHT,
                            label=f_text[:72],
                            scope=ev_scope,
                            project_id=primary_proj_id,
                            day=ev.day,
                            properties={
                                "summary": f_text,
                                "source_event_id": ev.event_id,
                                "status": "open",
                                "occurred_at": ev.occurred_at,
                                "importance": 0.88,
                            },
                        )
                        self.graph_store.upsert_node(f_node)
                        self._index_node(f_node, body=f"foresight todo reminder {f_text} {ev.title}")
                        self.graph_store.upsert_edge(
                            TemporalGraphEdge(
                                edge_id=make_edge_id(ev.event_id, EdgeType.FOLLOWS_UP, fid),
                                source_id=ev.event_id,
                                target_id=fid,
                                edge_type=EdgeType.FOLLOWS_UP,
                                scope=ev_scope,
                                graph_view=GraphView.SEMANTIC,
                                weight=0.88,
                                valid_at=ev.occurred_at,
                                created_at=now,
                            )
                        )

                    # MAGMA Causal view: link event's pitfalls/fixes to involved entities via CAUSED_BY
                    if ev.pitfalls and ev.entities:
                        lead_ent = self._ensure_entity(ev.entities[0])
                        self.graph_store.upsert_edge(
                            TemporalGraphEdge(
                                edge_id=make_edge_id(ev.event_id, EdgeType.CAUSED_BY, lead_ent),
                                source_id=ev.event_id,
                                target_id=lead_ent,
                                edge_type=EdgeType.CAUSED_BY,
                                scope=ev_scope,
                                graph_view=GraphView.CAUSAL,
                                weight=0.85,
                                valid_at=ev.occurred_at,
                                created_at=now,
                                properties={"pitfall": ev.pitfalls[0][:140]},
                            )
                        )

                    # Event -> Day (GLOBAL timeline; tagged with source_origin for physical layer separation)
                    self.graph_store.upsert_edge(
                        TemporalGraphEdge(
                            edge_id=make_edge_id(ev.event_id, EdgeType.OCCURRED_ON, day_node_id),
                            source_id=ev.event_id,
                            target_id=day_node_id,
                            edge_type=EdgeType.OCCURRED_ON,
                            scope=RelationScope.GLOBAL,
                            weight=round(0.6 + 0.4 * ev.importance, 3),
                            valid_at=ev.occurred_at,
                            created_at=now,
                            properties={"source_origin": ev.source_origin},
                        )
                    )

                    # Event -> Directory
                    for d in matched_dirs:
                        dir_proj = proj_id_by_root.get(d.project_root or "")
                        self.graph_store.upsert_edge(
                            TemporalGraphEdge(
                                edge_id=make_edge_id(ev.event_id, EdgeType.INVOLVES_DIR, d.dir_id),
                                source_id=ev.event_id,
                                target_id=d.dir_id,
                                edge_type=EdgeType.INVOLVES_DIR,
                                scope=RelationScope.LOCAL if dir_proj else RelationScope.GLOBAL,
                                weight=1.0,
                                valid_at=ev.occurred_at,
                                created_at=now,
                                properties={"path": d.path},
                            )
                        )

                    # Event -> Project
                    for pid in matched_proj_ids:
                        self.graph_store.upsert_edge(
                            TemporalGraphEdge(
                                edge_id=make_edge_id(ev.event_id, EdgeType.BELONGS_TO, pid),
                                source_id=ev.event_id,
                                target_id=pid,
                                edge_type=EdgeType.BELONGS_TO,
                                scope=RelationScope.LOCAL if len(matched_proj_ids) == 1 else RelationScope.GLOBAL,
                                weight=round(0.7 + 0.3 * ev.importance, 3),
                                valid_at=ev.occurred_at,
                                created_at=now,
                            )
                        )

                    # Event -> Entity (tagged with source_origin for asymmetric decay)
                    for ent_name in ev.entities:
                        eid = self._ensure_entity(ent_name)
                        day_touched_entities.add(eid)
                        self.graph_store.upsert_edge(
                            TemporalGraphEdge(
                                edge_id=make_edge_id(ev.event_id, EdgeType.MENTIONS, eid),
                                source_id=ev.event_id,
                                target_id=eid,
                                edge_type=EdgeType.MENTIONS,
                                scope=ev_scope,
                                weight=0.75 if ev.source_origin == "user_fact" else (0.60 if ev.source_origin == "tool_log" else 0.45),
                                valid_at=ev.occurred_at,
                                created_at=now,
                                properties={"source_origin": ev.source_origin},
                            )
                        )

                    # Bi-temporal FactClaim edges (with conflict invalidation)
                    for claim in ev.fact_claims:
                        subj_id = proj_id_by_name.get(claim.subject.lower()) or self._ensure_entity(claim.subject)
                        obj_id = proj_id_by_name.get(claim.obj.lower()) or self._ensure_entity(claim.obj)
                        day_touched_entities.add(obj_id)
                        claim_scope = RelationScope.LOCAL if subj_id.startswith("proj:") else RelationScope.GLOBAL
                        self.temporal.apply_claim(
                            claim=claim,
                            source_node_id=subj_id,
                            target_node_id=obj_id,
                            event_id=ev.event_id,
                            scope=claim_scope,
                        )

                # Link shared entities atomically within the same day transaction
                self._link_shared_entities(day_touched_entities, now)
                self.graph_store.append_event_log(
                    "day_delta_committed",
                    day_node_id,
                    {"day": day_summary.day, "events": len(day_summary.events)},
                )

            committed_days.append(day_summary.day)
            # Safe atomic boundary right after committing this day
            token.raise_if_cancelled(
                "s_graph_delta",
                policy="atomic_shield_boundary",
                partial_result={"days_committed": list(committed_days)},
            )

        return self.graph_store.get_stats()

    def _ensure_entity(self, name: str) -> str:
        eid = entity_node_id(name)
        existing = self.graph_store.get_node(eid)
        if existing is None:
            node = GraphNode(
                node_id=eid,
                node_type=NodeType.ENTITY,
                label=name.strip(),
                scope=RelationScope.GLOBAL,
                aliases=[name.strip()],
                properties={"name": name.strip()},
            )
            self.graph_store.upsert_node(node)
            self._index_node(node, body=name.strip())
        return eid

    def _link_shared_entities(self, touched_entities: set[str], now: str) -> None:
        if not touched_entities:
            return
        for ent_id in touched_entities:
            mention_edges = self.graph_store.list_edges(
                node_id=ent_id,
                edge_type=EdgeType.MENTIONS,
                only_valid=True,
            )
            event_nodes: list[GraphNode] = []
            proj_ids: set[str] = set()
            for edge in mention_edges:
                ev_id = edge.source_id if edge.target_id == ent_id else edge.target_id
                ev_node = self.graph_store.get_node(ev_id)
                if ev_node is not None and ev_node.node_type == NodeType.EVENT:
                    event_nodes.append(ev_node)
                    if ev_node.project_id:
                        proj_ids.add(ev_node.project_id)

            event_nodes.sort(key=lambda n: (n.day or "", n.node_id))
            for i in range(len(event_nodes)):
                for j in range(i + 1, min(len(event_nodes), i + 4)):
                    e1, e2 = event_nodes[i], event_nodes[j]
                    same_proj = bool(e1.project_id and e1.project_id == e2.project_id)
                    self.graph_store.upsert_edge(
                        TemporalGraphEdge(
                            edge_id=make_edge_id(e1.node_id, EdgeType.RELATES_TO, e2.node_id),
                            source_id=e1.node_id,
                            target_id=e2.node_id,
                            edge_type=EdgeType.RELATES_TO,
                            scope=RelationScope.LOCAL if same_proj else RelationScope.GLOBAL,
                            weight=0.65 if same_proj else 0.55,
                            valid_at=e2.properties.get("occurred_at") or now,
                            created_at=now,
                            properties={"via_entity": ent_id},
                        )
                    )

            sorted_projs = sorted(proj_ids)
            for i in range(len(sorted_projs)):
                for j in range(i + 1, len(sorted_projs)):
                    p1, p2 = sorted_projs[i], sorted_projs[j]
                    self.graph_store.upsert_edge(
                        TemporalGraphEdge(
                            edge_id=make_edge_id(p1, EdgeType.RELATES_TO, p2),
                            source_id=p1,
                            target_id=p2,
                            edge_type=EdgeType.RELATES_TO,
                            scope=RelationScope.GLOBAL,
                            weight=0.6,
                            valid_at=now,
                            created_at=now,
                            properties={"via_entity": ent_id},
                        )
                    )

    def _index_node(self, node: GraphNode, body: str) -> None:
        vec: list[float] | None = None
        if self.embedding_port is not None and self.embedding_port.is_available():
            try:
                vecs = self.embedding_port.embed([f"{node.label}\n{body}"[:1500]])
                if vecs:
                    vec = vecs[0]
            except Exception:
                vec = None
        self.search_index.upsert_document(
            node_id=node.node_id,
            node_type=node.node_type.value,
            scope=node.scope.value,
            project_id=node.project_id,
            day=node.day,
            title=node.label,
            body=body,
            embedding=vec,
        )

    @staticmethod
    def _match_event_directories(
        event: MemoryEvent,
        directories: list[DirectoryNode],
    ) -> list[DirectoryNode]:
        matched: dict[str, DirectoryNode] = {}

        def _match_path(raw_path: str) -> DirectoryNode | None:
            cand = raw_path.replace("\\", "/").rstrip("/").lower()
            best: DirectoryNode | None = None
            best_len = -1
            for d in directories:
                d_norm = d.path.replace("\\", "/").rstrip("/").lower()
                if cand == d_norm or cand.startswith(d_norm + "/"):
                    if len(d_norm) > best_len:
                        best = d
                        best_len = len(d_norm)
            if best is not None:
                return best
            for d in sorted(directories, key=lambda x: (-int(x.is_project), x.depth)):
                d_norm = d.path.replace("\\", "/").rstrip("/").lower()
                if d_norm.endswith("/" + cand) or d.name.lower() == cand:
                    return d
            return None

        for raw_p in event.related_paths:
            hit = _match_path(raw_p)
            if hit is not None:
                matched[hit.dir_id] = hit

        searchable = f"{event.title} {event.summary} {' '.join(event.entities)}".lower()
        for d in directories:
            if d.is_project and len(d.name) >= 3 and d.name.lower() in searchable:
                matched[d.dir_id] = d

        return list(matched.values())
