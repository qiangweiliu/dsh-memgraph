"""L4 Stage 1: Context Grounding (CWD/project anchor + temporal & time-travel extraction)."""

from __future__ import annotations

import re
from datetime import date, timedelta

from dsh_memgraph.domain.models import NodeType, QueryContext, ResolvedContext
from dsh_memgraph.domain.ports import GraphScopePort, GraphStorePort


EXPLICIT_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")

HISTORY_CUES = (
    "之前用", "原来用", "曾经", "历史", "以前用", "改之前", "迁移前", "旧方案",
    "previously", "used to", "before migrating", "before switching", "historical", "originally",
)


def extract_target_days(query: str, reference_day: date | None = None) -> list[str]:
    ref = reference_day or date.today()
    days: list[str] = []
    for m in EXPLICIT_DATE_RE.findall(query):
        if m not in days:
            days.append(m)
    low = query.lower()
    if "今天" in query or "today" in low:
        d = ref.isoformat()
        if d not in days:
            days.append(d)
    if "昨天" in query or "yesterday" in low:
        d = (ref - timedelta(days=1)).isoformat()
        if d not in days:
            days.append(d)
    if "前天" in query:
        d = (ref - timedelta(days=2)).isoformat()
        if d not in days:
            days.append(d)
    return days


class ContextGrounder:
    """Grounds a raw QueryContext into resolved project/directory anchors and temporal bounds."""

    def __init__(self, scope_port: GraphScopePort, graph_store: GraphStorePort) -> None:
        self.scope_port = scope_port
        self.graph_store = graph_store

    def ground(self, ctx: QueryContext) -> ResolvedContext:
        anchor = self.scope_port.resolve_anchor(
            cwd=ctx.cwd,
            active_project=ctx.active_project,
        )
        known_projects = [p.label for p in self.graph_store.list_nodes(node_type=NodeType.PROJECT)]
        ref_day = date.fromisoformat(ctx.active_day) if ctx.active_day else date.today()
        detected_days = extract_target_days(ctx.query, reference_day=ref_day)

        q_low = ctx.query.lower()
        include_invalidated = ctx.include_invalidated or any(cue in q_low for cue in HISTORY_CUES)

        return ResolvedContext(
            query=ctx.query,
            anchor_project_id=anchor.project_id,
            anchor_dir_id=anchor.dir_id,
            active_project_name=anchor.project_name,
            known_project_names=known_projects,
            detected_days=detected_days,
            as_of=ctx.as_of,
            include_invalidated=include_invalidated,
        )
