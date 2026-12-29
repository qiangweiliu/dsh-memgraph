"""L4 Stage 1: Context Grounding (CWD/project anchor + multi-dimensional temporal window extraction)."""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

from dsh_memgraph.domain.models import NodeType, QueryContext, ResolvedContext
from dsh_memgraph.domain.ports import GraphScopePort, GraphStorePort


EXPLICIT_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
ZH_FULL_YMD_RE = re.compile(r"(20\d{2})年(1[0-2]|0?[1-9])月(3[01]|[12]\d|0?[1-9])[日号]?")
ZH_MONTH_DAY_RE = re.compile(r"(?<!\d)(1[0-2]|0?[1-9])月(3[01]|[12]\d|0?[1-9])[日号]?")
# Strip UUIDs / session IDs / hex hashes before loose numeric date regexes
# so e.g. "session-5e4f1851-b1d4-4115-9ec2-1fab85923fcc" never extracts "2-1" -> "2026-02-01"
UUID_OR_HEX_ID_RE = re.compile(
    r"(?<![a-zA-Z0-9])(?:session-|run[:\-]|evt[:\-]|dir[:\-]|proj[:\-]|edge[:\-])?[0-9a-f]{4,}(?:-[0-9a-f]{3,})+(?![a-zA-Z0-9])",
    re.IGNORECASE,
)
# Guard against false positives like "第1-3步", "3-5行", "v1-2", "1-2个", or hex fragments "c2-1f"
SHORT_MD_RE = re.compile(
    r"(?<![a-zA-Z0-9第vV-])(?<!版本)(?<!章节)(1[0-2]|0?[1-9])-(3[01]|[12]\d|0?[1-9])(?![a-zA-Z0-9-步行列章条个次页版本])"
)
RECENT_DAYS_RE = re.compile(r"(?:最近|近|past\s+|last\s+)(\d{1,2})\s*(?:天|日|days?)", re.IGNORECASE)
ZH_YEAR_MONTH_RE = re.compile(r"(20\d{2})年(1[0-2]|0?[1-9])月份?")
ZH_MONTH_ONLY_RE = re.compile(r"(?<!\d)(1[0-2]|0?[1-9])月份?")
ZH_CN_MONTH_RE = re.compile(r"(十二|十一|十|九|八|七|六|五|四|三|二|一)月份?")
ZH_WEEKDAY_RE = re.compile(r"(上|本|这)?(?:周|星期)([一二三四五六日天])")

CN_MONTH_MAP: dict[str, int] = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
    "七": 7, "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12,
}
CN_WEEKDAY_MAP: dict[str, int] = {
    "一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6,
}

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


def _expand_month_days(year: int, month: int) -> list[str]:
    if not (1 <= month <= 12):
        return []
    _, last_day = calendar.monthrange(year, month)
    return [date(year, month, d).isoformat() for d in range(1, last_day + 1)]


def _resolve_month_year(month: int, ref: date) -> int:
    # If the user asks about a month strictly in the future of ref.year, refer to last year
    return ref.year - 1 if month > ref.month else ref.year


def extract_target_days(query: str, reference_day: date | None = None) -> list[str]:
    """Parse explicit dates, relative days, Chinese weekdays, month ranges, and recent N-day windows."""
    ref = reference_day or date.today()
    days: list[str] = []

    def _add(iso: str | None) -> None:
        if iso and iso not in days:
            days.append(iso)

    def _add_many(isos: list[str]) -> None:
        for iso in isos:
            _add(iso)

    # 1. Exact dates first (YYYY-MM-DD, YYYY年MM月DD日, MM月DD日, MM-DD)
    for m in EXPLICIT_DATE_RE.findall(query):
        _add(m)

    for y_str, m_str, d_str in ZH_FULL_YMD_RE.findall(query):
        try:
            _add(date(int(y_str), int(m_str), int(d_str)).isoformat())
        except ValueError:
            pass

    stripped_ymd = UUID_OR_HEX_ID_RE.sub(" ", ZH_FULL_YMD_RE.sub(" ", EXPLICIT_DATE_RE.sub(" ", query)))
    for m_str, d_str in ZH_MONTH_DAY_RE.findall(stripped_ymd):
        _add(_resolve_month_day(int(m_str), int(d_str), ref))

    stripped_md = ZH_MONTH_DAY_RE.sub(" ", stripped_ymd)
    for m_str, d_str in SHORT_MD_RE.findall(stripped_md):
        _add(_resolve_month_day(int(m_str), int(d_str), ref))

    # 2. Relative day & week expressions
    low = query.lower()
    if "今天" in query or "今日" in query or "today" in low:
        _add(ref.isoformat())
    if "昨天" in query or "昨日" in query or "yesterday" in low:
        _add((ref - timedelta(days=1)).isoformat())
    if "前天" in query:
        _add((ref - timedelta(days=2)).isoformat())

    # Specific Chinese weekdays (e.g. "上周二", "本周三", "周二下午3点") before broad week expansion
    matched_specific_weekday = False
    for prefix, wd_char in ZH_WEEKDAY_RE.findall(query):
        target_wd = CN_WEEKDAY_MAP[wd_char]
        matched_specific_weekday = True
        if prefix == "上":
            monday_this_week = ref - timedelta(days=ref.weekday())
            target_date = monday_this_week - timedelta(days=7) + timedelta(days=target_wd)
        elif prefix in {"本", "这"}:
            monday_this_week = ref - timedelta(days=ref.weekday())
            target_date = monday_this_week + timedelta(days=target_wd)
        else:
            delta = (ref.weekday() - target_wd) % 7
            target_date = ref - timedelta(days=delta)
        _add(target_date.isoformat())

    if not matched_specific_weekday:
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

    # 3. Month-level fuzzy windows (only after stripping exact day mentions so "10月15日" stays single-day)
    for y_str, m_str in ZH_YEAR_MONTH_RE.findall(stripped_md):
        _add_many(_expand_month_days(int(y_str), int(m_str)))

    stripped_ym = ZH_YEAR_MONTH_RE.sub(" ", stripped_md)
    for m_str in ZH_MONTH_ONLY_RE.findall(stripped_ym):
        m_num = int(m_str)
        _add_many(_expand_month_days(_resolve_month_year(m_num, ref), m_num))

    for cn_m in ZH_CN_MONTH_RE.findall(stripped_ym):
        m_num = CN_MONTH_MAP[cn_m]
        _add_many(_expand_month_days(_resolve_month_year(m_num, ref), m_num))

    if "本月" in query or "这个月" in query or "this month" in low:
        _add_many(_expand_month_days(ref.year, ref.month))
    if "上个月" in query or "上月" in query or "last month" in low:
        prev_year, prev_month = (ref.year - 1, 12) if ref.month == 1 else (ref.year, ref.month - 1)
        _add_many(_expand_month_days(prev_year, prev_month))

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
