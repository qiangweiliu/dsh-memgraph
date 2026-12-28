"""L4 Stage 1: Context Grounding (CWD/project anchor + strict temporal window extraction)."""

from __future__ import annotations

import re
from datetime import date, timedelta

from dsh_memgraph.domain.models import NodeType, QueryContext, ResolvedContext
from dsh_memgraph.domain.ports import GraphScopePort, GraphStorePort


EXPLICIT_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
ZH_MONTH_DAY_RE = re.compile(r"(?<!\d)(1[0-2]|0?[1-9])月(3[01]|[12]\d|0?[1-9])[日号]?")
# Guard against false positives like "第1-3步", "3-5行", "v1-2", "1-2个"
SHORT_MD_RE = re.compile(
    r"(?<![第vV\d-])(?<!版本)(?<!章节)(1[0-2]|0?[1-9])-(3[01]|[12]\d|0?[1-9])(?![-\d步行列章条个次页版本])"
)
RECENT_DAYS_RE = re.compile(r"(?:最近|近|past\s+|last\s+)(\d{1,2})\s*(?:天|日|days?)", re.IGNORECASE)

HISTORY_CUES = (
    "之前用", "原来用", "曾经", "历史", "以前用", "改之前", "迁移前", "旧方案",
    "previously", "used to", "before migrating", "before switching", "historical", "originally",
)


def _resolve_month_day(month: int, day_num: int, ref: date) -> str | None:
    try:
        candidate = date(ref.year, month, day_num)
    except ValueError:
        return None
    if candidate > ref + timedelta(days=7):
        try:
            candidate = date(ref.year - 1, month, day_num)
        except ValueError:
            return None
    return candidate.isoformat()


def extract_target_days(query: str, reference_day: date | None = None) -> list[str]:
    """Parse explicit dates, relative Chinese/English day references, and recent N-day windows."""
    ref = reference_day or date.today()
    days: list[str] = []

    def _add(iso: str | None) -> None:
        if iso and iso not in days:
            days.append(iso)

    for m in EXPLICIT_DATE_RE.findall(query):
        _add(m)

    for m_str, d_str in ZH_MONTH_DAY_RE.findall(query):
        _add(_resolve_month_day(int(m_str), int(d_str), ref))

    # Strip full YYYY-MM-DD before matching standalone MM-DD (e.g. "12-27")
    stripped_full = EXPLICIT_DATE_RE.sub(" ", query)
    for m_str, d_str in SHORT_MD_RE.findall(stripped_full):
        _add(_resolve_month_day(int(m_str), int(d_str), ref))

    low = query.lower()
    if "今天" in query or "今日" in query or "today" in low:
        _add(ref.isoformat())
    if "昨天" in query or "昨日" in query or "yesterday" in low:
        _add((ref - timedelta(days=1)).isoformat())
    if "前天" in query:
        _add((ref - timedelta(days=2)).isoformat())
    if "本周" in query or "这周" in query or "this week" in low:
        for offset in range(ref.weekday() + 1):
            _add((ref - timedelta(days=offset)).isoformat())
    if "上周" in query or "last week" in low:
        last_sun = ref - timedelta(days=ref.weekday() + 1)
        for offset in range(7):
            _add((last_sun - timedelta(days=offset)).isoformat())
    if "近一周" in query or "最近一周" in query or "这几天" in query:
        for offset in range(7):
            _add((ref - timedelta(days=offset)).isoformat())

    for n_str in RECENT_DAYS_RE.findall(query):
        n = max(1, min(30, int(n_str)))
        for offset in range(n):
            _add((ref - timedelta(days=offset)).isoformat())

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
