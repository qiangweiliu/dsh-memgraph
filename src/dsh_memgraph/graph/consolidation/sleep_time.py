"""L2C: Sleep-Time Compute (Letta/Anthropic 'Dreaming' + A-MEM Evolution + Hindsight Beliefs).

Runs offline / during idle consolidation cycles to:
1. Distill reusable Procedural Playbooks (`NodeType.PROCEDURAL`) from episodes containing
   pitfalls + verified fixes/decisions or explicit standing constraints;
2. Evolve historical unresolved pitfall episodes by linking them (`EdgeType.RESOLVED_BY`,
   `GraphView.CAUSAL`) to newer resolution episodes across days (A-MEM Memory Evolution);
3. Recalibrate multi-evidence active `FACT_CLAIM` beliefs smoothly using `support_count`.
"""

from __future__ import annotations

import hashlib
import math
import re
from datetime import datetime, timezone

from dsh_memgraph.domain.models import (
    EdgeType,
    GraphNode,
    GraphView,
    NodeType,
    RelationScope,
    TemporalGraphEdge,
)
from dsh_memgraph.domain.ports import EmbeddingPort, GraphStorePort, SearchIndexPort
from dsh_memgraph.graph.delta_builder import make_edge_id


RESOLUTION_CUE_RE = re.compile(
    r"(?:修复|解决|搞定|已修|已解决|通过|根因|改为|改用|绕过|规避|fixed|resolved|solved|workaround|patched|verified)",
    re.IGNORECASE,
)
TOKEN_RE = re.compile(r"[a-z0-9_.-]{2,}|[\u4e00-\u9fff]{2,}")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sig_tokens(text: str) -> set[str]:
    low = (text or "").lower()
    out: set[str] = set()
    for m in TOKEN_RE.findall(low):
        if m[0] >= "\u4e00" and len(m) > 2:
            for i in range(len(m) - 1):
                out.add(m[i : i + 2])
        else:
            out.add(m)
    return out


def _overlap_ratio(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / max(1, min(len(a), len(b)))


def run_sleep_time_consolidation(
    graph_store: GraphStorePort,
    search_index: SearchIndexPort,
    embedding_port: EmbeddingPort | None = None,
) -> tuple[int, int, int]:
    """Execute one idempotent Sleep-Time Compute pass.

    Returns: `(procedural_rules_distilled, beliefs_reinforced, events_evolved)`.
    """
    now = _utc_now_iso()
    all_events = graph_store.list_nodes(node_type=NodeType.EVENT)
    existing_proc = {n.node_id: n for n in graph_store.list_nodes(node_type=NodeType.PROCEDURAL)}

    distilled = 0
    evolved = 0
    reinforced = 0

    # 1. Trajectory -> Procedural Playbook Distillation (pitfalls + fix/decision OR explicit constraint)
    for ev in all_events:
        props = ev.properties or {}
        if str(props.get("source_origin") or "") == "agent_output":
            continue
        pitfalls = [str(p).strip() for p in (props.get("pitfalls") or []) if str(p).strip()]
        decisions = [str(d).strip() for d in (props.get("decisions") or []) if str(d).strip()]
        steps = [str(s).strip() for s in (props.get("process_steps") or []) if str(s).strip()]
        event_kind = str(props.get("event_kind") or "")

        is_playbook_candidate = (
            (bool(pitfalls) and (bool(decisions or steps) or bool(RESOLUTION_CUE_RE.search(ev.summary_text))))
            or (event_kind == "constraint")
        )
        if not is_playbook_candidate:
            continue

        symptom = pitfalls[0] if pitfalls else ev.label
        remedy = decisions[0] if decisions else (steps[0] if steps else ev.summary_text)
        key_seed = f"{ev.project_id or 'global'}|{symptom[:64].lower()}"
        proc_id = f"proc:{hashlib.sha1(key_seed.encode('utf-8')).hexdigest()[:10]}"
        title = f"避坑经验: {symptom[:56]}"
        summary = (
            f"[约束] {remedy[:220]}"
            if event_kind == "constraint" and symptom == remedy
            else f"[现象] {symptom[:140]} → [验证解法] {remedy[:160]}"
        )

        prev = existing_proc.get(proc_id)
        source_ids = list(prev.properties.get("source_event_ids", [])) if prev else []
        if ev.node_id not in source_ids:
            source_ids.append(ev.node_id)
        support = max(len(source_ids), int(prev.properties.get("support_count", 1)) if prev else 1)

        proc_node = GraphNode(
            node_id=proc_id,
            node_type=NodeType.PROCEDURAL,
            label=title,
            scope=ev.scope,
            project_id=ev.project_id,
            day=ev.day,
            properties={
                "summary": summary,
                "symptom": symptom[:180],
                "remedy": remedy[:220],
                "source_event_ids": source_ids[-8:],
                "support_count": support,
                "importance": round(min(0.98, 0.86 + 0.03 * min(support, 4)), 2),
                "memory_layer": "procedural",
                "related_paths": ev.related_paths_list[:4],
                "entities": list(props.get("entities") or [])[:6],
            },
        )
        graph_store.upsert_node(proc_node)
        existing_proc[proc_id] = proc_node

        vec: list[float] | None = None
        if embedding_port is not None and embedding_port.is_available():
            try:
                vecs = embedding_port.embed([f"{title}\n{summary}"[:1200]])
                if vecs:
                    vec = vecs[0]
            except Exception:
                vec = None
        search_index.upsert_document(
            node_id=proc_id,
            node_type=NodeType.PROCEDURAL.value,
            scope=proc_node.scope.value,
            project_id=proc_node.project_id,
            day=proc_node.day,
            title=title,
            body=f"procedural playbook skill {summary} {' '.join(proc_node.properties.get('entities', []))}",
            embedding=vec,
        )
        graph_store.upsert_edge(
            TemporalGraphEdge(
                edge_id=make_edge_id(ev.node_id, EdgeType.RESOLVED_BY, proc_id),
                source_id=ev.node_id,
                target_id=proc_id,
                edge_type=EdgeType.RESOLVED_BY,
                scope=ev.scope,
                graph_view=GraphView.CAUSAL,
                weight=round(min(1.25, 0.92 + 0.06 * math.log1p(support)), 3),
                support_count=support,
                valid_at=str(props.get("occurred_at") or now),
                created_at=now,
                properties={"distilled_by": "sleep_time"},
            )
        )
        if prev is None:
            distilled += 1

    # 2. A-MEM Retrospective Memory Evolution: link unresolved older pitfall events to newer fix events
    chronological = sorted(
        [e for e in all_events if str((e.properties or {}).get("source_origin") or "") != "agent_output"],
        key=lambda n: (str((n.properties or {}).get("occurred_at") or n.day or ""), n.node_id),
    )
    pitfall_events = [
        e for e in chronological
        if (e.properties or {}).get("pitfalls") and not (e.properties or {}).get("resolved_by_event_id")
    ]
    for old_ev in pitfall_events:
        old_ts = str((old_ev.properties or {}).get("occurred_at") or old_ev.day or "")
        old_toks = _sig_tokens(f"{old_ev.label} {' '.join((old_ev.properties or {}).get('pitfalls', []))} {' '.join((old_ev.properties or {}).get('entities', []))}")
        if len(old_toks) < 2:
            continue
        for newer_ev in reversed(chronological):
            if newer_ev.node_id == old_ev.node_id:
                continue
            new_ts = str((newer_ev.properties or {}).get("occurred_at") or newer_ev.day or "")
            if new_ts <= old_ts:
                break
            if old_ev.project_id and newer_ev.project_id and old_ev.project_id != newer_ev.project_id:
                continue
            new_text = f"{newer_ev.label} {newer_ev.summary_text} {' '.join((newer_ev.properties or {}).get('decisions', []))}"
            if not RESOLUTION_CUE_RE.search(new_text):
                continue
            new_toks = _sig_tokens(f"{new_text} {' '.join((newer_ev.properties or {}).get('entities', []))}")
            if _overlap_ratio(old_toks, new_toks) >= 0.35:
                old_ev.properties["resolved_by_event_id"] = newer_ev.node_id
                old_ev.properties["resolved_at"] = new_ts
                graph_store.upsert_node(old_ev)
                graph_store.upsert_edge(
                    TemporalGraphEdge(
                        edge_id=make_edge_id(old_ev.node_id, EdgeType.RESOLVED_BY, newer_ev.node_id),
                        source_id=old_ev.node_id,
                        target_id=newer_ev.node_id,
                        edge_type=EdgeType.RESOLVED_BY,
                        scope=RelationScope.LOCAL if (old_ev.project_id and old_ev.project_id == newer_ev.project_id) else RelationScope.GLOBAL,
                        graph_view=GraphView.CAUSAL,
                        weight=0.95,
                        valid_at=new_ts or now,
                        created_at=now,
                        properties={"evolution": "amem_retrospective_resolution"},
                    )
                )
                evolved += 1
                break

    # 3. Hindsight Belief Confidence Recalibration over active FACT_CLAIM edges
    active_claims = graph_store.list_edges(edge_type=EdgeType.FACT_CLAIM, only_valid=True, include_archived=False)
    for edge in active_claims:
        if edge.support_count >= 2:
            base_w = float(edge.properties.get("base_weight", edge.weight))
            target_w = round(min(1.40, base_w + 0.10 * math.log1p(edge.support_count - 1)), 3)
            if abs(target_w - edge.weight) >= 0.01:
                edge.properties["base_weight"] = base_w
                edge.weight = target_w
                graph_store.upsert_edge(edge)
                reinforced += 1

    if distilled or evolved or reinforced:
        graph_store.append_event_log(
            "sleep_time_consolidation",
            "consolidation:sleep",
            {
                "procedural_rules_distilled": distilled,
                "beliefs_reinforced": reinforced,
                "events_evolved": evolved,
            },
        )

    return distilled, reinforced, evolved
