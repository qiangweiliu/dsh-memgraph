"""L2C: Offline entity alias resolution & deduplication."""

from __future__ import annotations

import re
from collections import defaultdict

from dsh_memgraph.domain.models import NodeType
from dsh_memgraph.domain.ports import GraphStorePort, SearchIndexPort


def canonical_entity_key(name: str) -> str:
    """Normalize punctuation/case so 'alpha-api', 'alpha_api', and 'AlphaAPI' unify."""
    return re.sub(r"[\s_\-.]+", "", name.strip().lower())


def resolve_duplicate_entities(
    graph_store: GraphStorePort,
    search_index: SearchIndexPort,
) -> int:
    """Merge duplicate ENTITY nodes into one canonical node while preserving aliases."""
    entities = graph_store.list_nodes(node_type=NodeType.ENTITY)
    groups: dict[str, list] = defaultdict(list)
    for node in entities:
        key = canonical_entity_key(node.label)
        if len(key) >= 3:
            groups[key].append(node)

    merged_count = 0
    for _key, members in groups.items():
        if len(members) <= 1:
            continue
        # Choose canonical entity by highest incident edge degree, then shortest clean label
        ranked = sorted(
            members,
            key=lambda n: (-len(graph_store.list_edges(node_id=n.node_id)), len(n.label), n.node_id),
        )
        canonical = ranked[0]
        aliases = list(dict.fromkeys(list(canonical.aliases) + [canonical.label]))

        for dup in ranked[1:]:
            for a in list(dup.aliases) + [dup.label]:
                if a not in aliases:
                    aliases.append(a)
            graph_store.merge_entity_nodes(
                canonical_id=canonical.node_id,
                duplicate_id=dup.node_id,
                merged_aliases=aliases,
            )
            search_index.delete_document(dup.node_id)
            merged_count += 1

        search_index.upsert_document(
            node_id=canonical.node_id,
            node_type=canonical.node_type.value,
            scope=canonical.scope.value,
            project_id=canonical.project_id,
            day=canonical.day,
            title=canonical.label,
            body=" ".join(aliases),
        )
    return merged_count
