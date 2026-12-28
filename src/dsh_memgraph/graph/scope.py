"""L2B: Scope partitioning view (Local Subgraph vs Global Graph) and Mermaid rendering."""

from __future__ import annotations

import re
from collections import defaultdict, deque
from typing import Any

from dsh_memgraph.domain.models import (
    AnchorResolution,
    GlobalGraphView,
    GraphNode,
    LocalSubgraphView,
    NodeType,
    RelationScope,
    TemporalGraphEdge,
)
from dsh_memgraph.domain.ports import DirectoryStorePort, GraphScopePort, GraphStorePort
from dsh_memgraph.graph.delta_builder import project_node_id


class GraphScopeView(GraphScopePort):
    """Implements GraphScopePort providing strictly partitioned Local Subgraph and Global Graph views."""

    def __init__(
        self,
        graph_store: GraphStorePort,
        directory_store: DirectoryStorePort,
    ) -> None:
        self.graph_store = graph_store
        self.directory_store = directory_store

    def resolve_anchor(
        self,
        cwd: str | None = None,
        active_project: str | None = None,
    ) -> AnchorResolution:
        """Resolve runtime CWD or project name to typed AnchorResolution."""
        proj_id: str | None = None
        dir_id: str | None = None
        proj_name: str | None = None

        if cwd:
            directories = self.directory_store.list_directories(only_existing=True)
            cand = cwd.replace("\\", "/").rstrip("/").lower()
            best = None
            best_len = -1
            for d in directories:
                d_norm = d.path.replace("\\", "/").rstrip("/").lower()
                if cand == d_norm or cand.startswith(d_norm + "/"):
                    if len(d_norm) > best_len:
                        best = d
                        best_len = len(d_norm)
            if best is not None:
                dir_id = best.dir_id
                if best.project_root:
                    proj_dir = self.directory_store.get_by_path(best.project_root)
                    if proj_dir is not None:
                        proj_id = project_node_id(proj_dir.dir_id)
                        proj_name = proj_dir.name

        if proj_id is None and active_project:
            target = active_project.strip().lower()
            for p in self.graph_store.list_nodes(node_type=NodeType.PROJECT):
                if p.label.lower() == target or str(p.path_str or "").lower().endswith(target):
                    proj_id = p.node_id
                    proj_name = p.label
                    if dir_id is None:
                        dir_id = p.properties.get("dir_id")
                    break

        return AnchorResolution(project_id=proj_id, dir_id=dir_id, project_name=proj_name)

    def extract_local_subgraph(
        self,
        project_id: str | None,
        dir_id: str | None = None,
        max_hops: int = 2,
        only_valid: bool = True,
        as_of: str | None = None,
    ) -> LocalSubgraphView:
        """Extract strictly project-scoped Local Subgraph + hop distances from anchors."""
        if not project_id and not dir_id:
            return LocalSubgraphView(nodes={}, edges=[], anchor_distances={})

        all_nodes = {n.node_id: n for n in self.graph_store.list_nodes()}
        all_edges = self.graph_store.list_edges(only_valid=only_valid, as_of=as_of)
        adj = self.build_adjacency(all_edges)

        anchors = [a for a in (dir_id, project_id) if a and a in all_nodes]
        distances: dict[str, int] = {}
        queue: deque[tuple[str, int]] = deque()
        for a in anchors:
            distances[a] = 0
            queue.append((a, 0))

        if project_id:
            for n in all_nodes.values():
                if n.project_id == project_id and n.node_id not in distances:
                    distances[n.node_id] = 1
                    queue.append((n.node_id, 1))

        while queue:
            cur_id, dist = queue.popleft()
            if dist >= max_hops:
                continue
            for nb_id, edge in adj.get(cur_id, []):
                nb = all_nodes.get(nb_id)
                if nb is None:
                    continue
                if nb.node_type == NodeType.EVENT and nb.project_id and project_id and nb.project_id != project_id:
                    continue
                if nb.node_type == NodeType.PROJECT and project_id and nb.node_id != project_id:
                    continue
                is_local = (
                    edge.scope == RelationScope.LOCAL
                    or (project_id is not None and nb.project_id == project_id)
                    or (cur_id in anchors and nb.node_type in {NodeType.EVENT, NodeType.ENTITY})
                )
                if not is_local:
                    continue
                if nb_id not in distances:
                    distances[nb_id] = dist + 1
                    queue.append((nb_id, dist + 1))

        local_nodes = {nid: all_nodes[nid] for nid in distances}
        local_edges = [e for e in all_edges if e.source_id in local_nodes and e.target_id in local_nodes]
        return LocalSubgraphView(nodes=local_nodes, edges=local_edges, anchor_distances=distances)

    def load_global_graph(
        self,
        only_valid: bool = True,
        as_of: str | None = None,
    ) -> GlobalGraphView:
        nodes = {n.node_id: n for n in self.graph_store.list_nodes()}
        edges = self.graph_store.list_edges(only_valid=only_valid, as_of=as_of)
        return GlobalGraphView(nodes=nodes, edges=edges)

    def export_mermaid(
        self,
        scope: RelationScope | None = None,
        project_id: str | None = None,
        only_valid: bool = True,
        max_nodes: int = 40,
    ) -> str:
        nodes = self.graph_store.list_nodes(scope=scope, project_id=project_id)[:max_nodes]
        node_ids = {n.node_id for n in nodes}
        edges = [
            e
            for e in self.graph_store.list_edges(scope=scope, only_valid=only_valid)
            if e.source_id in node_ids and e.target_id in node_ids
        ]

        def safe_id(nid: str) -> str:
            return re.sub(r"[^a-zA-Z0-9_]", "_", nid)

        def safe_label(node: GraphNode) -> str:
            short = node.label.replace('"', "'")[:36]
            return f"[{node.node_type.value}] {short}"

        lines = ["flowchart LR"]
        for n in nodes:
            lines.append(f'  {safe_id(n.node_id)}["{safe_label(n)}"]')
        for e in edges:
            tag = e.edge_type.value
            if e.edge_type.value == "FACT_CLAIM" and e.properties.get("predicate"):
                tag = f"{e.properties['predicate']}"
            if e.invalid_at:
                tag += " (invalidated)"
            lines.append(f"  {safe_id(e.source_id)} -->|{tag}| {safe_id(e.target_id)}")
        return "\n".join(lines)

    @staticmethod
    def build_adjacency(edges: list[TemporalGraphEdge]) -> dict[str, list[tuple[str, TemporalGraphEdge]]]:
        adj: dict[str, list[tuple[str, TemporalGraphEdge]]] = defaultdict(list)
        for e in edges:
            adj[e.source_id].append((e.target_id, e))
            adj[e.target_id].append((e.source_id, e))
        return adj
