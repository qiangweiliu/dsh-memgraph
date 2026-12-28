"""L1A: Pluggable daily extractors with A-MAC/CoALA-inspired Admission Write Gate & Deduplication."""

from __future__ import annotations

import hashlib
import re
from abc import abstractmethod
from collections import defaultdict
from typing import Any

from dsh_memgraph.domain.config import SummarizationConfig
from dsh_memgraph.domain.models import DaySummary, FactClaim, MemoryEvent, RawMemoryRecord
from dsh_memgraph.domain.ports import DayExtractorPort, LLMPort, llm_usage_layer
from dsh_memgraph.ingestion.summarization.provenance import build_provenance_pointers


WIN_PATH_RE = re.compile(r"[A-Za-z]:\\(?:[^\\/:*?\"<>|\r\n\s,，。;；]+\\?)+")
POSIX_PATH_RE = re.compile(r"(?<!\w)(?:/[A-Za-z0-9._-]+){2,}")
REL_PATH_RE = re.compile(r"(?<!\w)(?:workspaces|src|app|packages|services|docs|tests|scripts|config)/[A-Za-z0-9._/-]+")
BACKTICK_RE = re.compile(r"`([^`]{2,48})`")
HASHTAG_RE = re.compile(r"#([A-Za-z0-9_\-\u4e00-\u9fff]{2,32})")
TECH_TOKEN_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_.-]{2,32}\b")
DATE_TOKEN_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")

# Lightweight semantic claim patterns for offline bi-temporal fact tracking
CLAIM_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(?P<subj>[A-Za-z0-9_-]{3,32})[^。\n]{0,24}?(?:缓存|cache)[^。\n]{0,16}?(?:迁移到|迁移至|改为|切换为|切换到|选用|采用|使用|引入|uses?|switched to)\s*`?(?P<obj>[A-Za-z0-9_.-]{2,32})`?",
            re.IGNORECASE,
        ),
        "uses_cache",
    ),
    (
        re.compile(
            r"(?P<subj>[A-Za-z0-9_-]{3,32})[^。\n]{0,24}?(?:数据库|存储|database|storage|db)[^。\n]{0,16}?(?:迁移到|迁移至|改为|切换为|切换到|选用|采用|使用|uses?|switched to)\s*`?(?P<obj>[A-Za-z0-9_.-]{2,32})`?",
            re.IGNORECASE,
        ),
        "uses_database",
    ),
    (
        re.compile(
            r"(?P<subj>[A-Za-z0-9_-]{3,32})\s+(?:uses|adopted|switched to|migrated to)\s+`?(?P<obj>[A-Za-z0-9_.-]{2,32})`?",
            re.IGNORECASE,
        ),
        "uses_tech",
    ),
]

HIGH_SIGNAL_KEYWORDS = (
    "决定", "结论", "完成", "修复", "重构", "上线", "发布", "架构", "设计", "迁移",
    "优化", "新增", "解决", "阻塞", "方案", "接口", "数据库", "图谱", "插件", "切换",
    "诊断", "分析", "脚本", "导入", "配置", "部署",
    "decided", "decision", "fixed", "completed", "deployed", "released",
    "refactored", "architecture", "design", "migrated", "resolved", "implemented",
    "schema", "bug", "incident", "milestone", "switched",
)

DECISION_CUES = (
    "决定", "采用", "确定", "改为", "选用", "最终", "结论", "方案", "切换为", "迁移至", "迁移到",
    "decided", "chose", "switched to", "migrated to", "will use", "conclusion", "agreed",
)

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "have", "has",
    "was", "were", "are", "not", "but", "can", "will", "should", "about", "today",
    "user", "assistant", "system", "http", "https", "true", "false", "none", "null",
    "src", "docs", "workspaces", "services",
}

# Write-Gate Noise & Self-Pollution Patterns
TRIVIAL_SMOKE_RE = re.compile(
    r"^(?:tst|test|testing|ping|pong|hello|hi|hey|ok|123|你好|测试|冒烟测试|连通性测试|在吗)[\s!！。.？?]*$",
    re.IGNORECASE,
)
SCAFFOLD_LINE_RE = re.compile(
    r"^(?:#{1,6}\s*)?(?:Primary Request and Intent|Key Technical Concepts|Key Context|Files and Code Sections|"
    r"Errors and Fixes|Problem Solving|All user messages|Pending Tasks|Current Work|Current Progress|"
    r"Next Steps|Recent Actions|Optional Next Step|Context Checkpoint|System Reminder|Conversation Summary|"
    r"Current runtime context\.?|No substantive task has been started.*|一切正常[，,\s]*随时可以开始|"
    r"冒烟测试连接[，,\s]*无实质任务|有什么(?:需要帮忙|我可以帮).*|随时告诉我.*).*$",
    re.IGNORECASE,
)
META_MEMORY_QUERY_RE = re.compile(
    r"(?:"
    r"dsh\s*(?:在)?(?:当前|这台|本机)?\s*(?:pc|电脑|机器)?\s*(?:上)?(?:完成了|做过|做了)(?:哪些|那些|什么)任务"
    r"|(?:今天|昨天|前天|最近\d*天?|本周|上周)\s*(?:完成了|做过|做了|干了)(?:哪些|那些|什么)(?:任务|事情|事)?"
    r"|查(?:一下|看|找)?(?:本机|历史|之前的)?(?:任务|记忆|记录)"
    r"|(?:what|which)\s+tasks?\s+(?:did\s+)?(?:dsh|you|we)\s+(?:do|complete|finish)"
    r")",
    re.IGNORECASE,
)
SELF_ECHO_PHRASES = (
    "<dsh-memgraph-memory>",
    "根据本机 DSH 会话历史记忆图谱",
    "根据本机记忆图谱",
    "根据本机的记忆图谱",
    "记忆图谱记录",
    "dsh-memgraph 全局记忆图谱",
    "我没有访问你本地PC",
    "我没有访问你本地 PC",
    "无法访问你本地PC",
    "无法访问你本地 PC",
    "当前记忆图谱中未检索到",
    "No substantive task has been started",
    "connectivity/smoke-test",
)


class DayExtractor(DayExtractorPort):
    """Extracts structured MemoryEvents and FactClaims from one day's raw records."""

    @abstractmethod
    def extract_day(self, day: str, records: list[RawMemoryRecord]) -> DaySummary:
        ...


def extract_paths(text: str, cwd: str | None = None) -> list[str]:
    paths: list[str] = []
    if cwd and cwd.strip():
        paths.append(cwd.strip())
    for regex in (WIN_PATH_RE, POSIX_PATH_RE, REL_PATH_RE):
        for match in regex.findall(text):
            cleaned = match.rstrip(".,;:)]}'\"")
            if cleaned and cleaned not in paths:
                paths.append(cleaned)
    return paths


def extract_entities(records: list[RawMemoryRecord]) -> list[str]:
    counts: dict[str, int] = defaultdict(int)
    for rec in records:
        for tag in rec.tags:
            t = tag.strip()
            if len(t) >= 2 and t not in {"dsh-session", "user", "assistant", "compaction"}:
                counts[t] += 3
        for m in BACKTICK_RE.findall(rec.content):
            token = m.strip()
            if "/" not in token and "\\" not in token and len(token) <= 32:
                counts[token] += 3
        for m in HASHTAG_RE.findall(rec.content):
            counts[m] += 3
        for m in TECH_TOKEN_RE.findall(rec.content):
            low = m.lower()
            if low in STOPWORDS or low.startswith("202"):
                continue
            if any(c.isupper() for c in m[1:]) or "_" in m or "-" in m or m[0].isupper():
                counts[m] += 2
            else:
                counts[m] += 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))
    return [k for k, score in ranked if score >= 2][:14]


def extract_fact_claims(cluster: list[RawMemoryRecord]) -> list[FactClaim]:
    claims: list[FactClaim] = []
    seen: set[tuple[str, str, str]] = set()
    for rec in cluster:
        for pattern, predicate in CLAIM_PATTERNS:
            for match in pattern.finditer(rec.content):
                subj = match.group("subj").strip()
                obj = match.group("obj").strip()
                key = (subj.lower(), predicate, obj.lower())
                if subj.lower() != obj.lower() and key not in seen:
                    seen.add(key)
                    claims.append(
                        FactClaim(
                            subject=subj,
                            predicate=predicate,
                            obj=obj,
                            occurred_at=rec.timestamp,
                            confidence=0.82,
                        )
                    )
    return claims


def _is_scaffold_or_echo_sentence(sentence: str) -> bool:
    s = sentence.strip()
    if not s:
        return True
    if s.startswith("|") or s.count("|") >= 2:
        return True
    if SCAFFOLD_LINE_RE.match(s):
        return True
    if any(p in s for p in SELF_ECHO_PHRASES):
        return True
    return False


def _token_set_for_dedup(text: str) -> set[str]:
    low = re.sub(r"\s+", " ", text.lower()).strip()
    tokens: set[str] = set(re.findall(r"[a-z0-9_.-]{2,}", low))
    for run in re.findall(r"[\u4e00-\u9fff]+", low):
        if len(run) <= 2:
            tokens.add(run)
        else:
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
    return tokens


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


class HeuristicExtractor(DayExtractor):
    """Zero-dependency offline daily extractor with Admission Write Gate & Intra-Day Deduplication."""

    def __init__(self, config: SummarizationConfig | None = None) -> None:
        self.config = config or SummarizationConfig()

    def extract_day(self, day: str, records: list[RawMemoryRecord]) -> DaySummary:
        filtered = [
            r
            for r in records
            if len(r.content.strip()) >= self.config.min_record_chars
            and not any(p in r.content for p in SELF_ECHO_PHRASES)
        ]
        if not filtered:
            return DaySummary(
                day=day,
                overview=f"{day} 无有效实质任务记录。",
                events=[],
                source_files=sorted({r.source_path for r in records}),
                record_count=len(records),
            )

        clusters = self._cluster_records(filtered)
        raw_events: list[MemoryEvent] = []
        for idx, cluster in enumerate(clusters, start=1):
            if not self._admit_cluster(cluster):
                continue
            ev = self._extract_cluster(day, idx, cluster)
            if ev is not None:
                raw_events.append(ev)

        events = self._deduplicate_events(raw_events)[: self.config.max_events_per_day]
        events.sort(key=lambda e: (-e.importance, e.event_id))

        if not events:
            return DaySummary(
                day=day,
                overview=f"{day} 仅包含连通性测试或元查询，无实质任务记录。",
                events=[],
                source_files=sorted({r.source_path for r in records}),
                record_count=len(records),
            )

        top_titles = [e.title for e in events[:4]]
        overview = (
            f"{day} 共梳理 {len(events)} 件实质事件（源自 {len(filtered)} 条有效记录）："
            + "；".join(top_titles)
        )
        return DaySummary(
            day=day,
            overview=overview,
            events=events,
            source_files=sorted({r.source_path for r in records}),
            record_count=len(records),
        )

    @staticmethod
    def _admit_cluster(cluster: list[RawMemoryRecord]) -> bool:
        """A-MAC / CoALA inspired Write Gate: reject smoke tests, scaffold-only chunks, and meta-memory queries."""
        user_recs = [r for r in cluster if r.role == "user"]
        user_texts = [r.content.strip() for r in user_recs if r.content.strip()]

        # 1. Reject pure smoke-test / connectivity ping sessions
        if user_texts and all(TRIVIAL_SMOKE_RE.match(t) for t in user_texts):
            return False

        # 2. Reject pure meta-memory read queries (asking the memory plugin what it remembers is a READ, not a new event!)
        if user_texts and all(META_MEMORY_QUERY_RE.search(t) for t in user_texts):
            return False

        # 3. Ensure at least one substantive non-scaffold, non-echo sentence survives
        substantive = []
        for rec in cluster:
            for line in re.split(r"[\n。！？!?]+", rec.content):
                cleaned = line.lstrip("#-*• ").strip()
                if len(cleaned) < 6:
                    continue
                if TRIVIAL_SMOKE_RE.match(cleaned) or _is_scaffold_or_echo_sentence(cleaned):
                    continue
                substantive.append(cleaned)
        return len(substantive) > 0

    @staticmethod
    def _cluster_records(records: list[RawMemoryRecord]) -> list[list[RawMemoryRecord]]:
        grouped: dict[str, list[RawMemoryRecord]] = {}
        order: list[str] = []
        for idx, rec in enumerate(records):
            if rec.session_id:
                key = f"sess:{rec.session_id}"
            elif rec.cwd:
                key = f"cwd:{rec.cwd}"
            else:
                key = f"file:{rec.source_path}:{idx // 4}"
            if key not in grouped:
                grouped[key] = []
                order.append(key)
            grouped[key].append(rec)
        return [grouped[k] for k in order]

    @staticmethod
    def _extract_cluster(day: str, index: int, cluster: list[RawMemoryRecord]) -> MemoryEvent | None:
        # Prioritize user utterances first so titles reflect the actual user goal rather than assistant boilerplate
        ordered_recs = sorted(cluster, key=lambda r: (0 if r.role == "user" else 1 if r.role == "summary" else 2, r.timestamp))
        sentences: list[str] = []
        for rec in ordered_recs:
            for raw_s in re.split(r"[\n。！？!?]+", rec.content):
                cleaned = raw_s.strip()
                if len(cleaned) < 6:
                    continue
                if _is_scaffold_or_echo_sentence(cleaned):
                    continue
                if TRIVIAL_SMOKE_RE.match(cleaned):
                    continue
                sentences.append(cleaned)

        if not sentences:
            return None

        best_sentence = sentences[0].lstrip("#-*• ").strip()
        best_score = -999
        for s in sentences:
            clean_s = s.lstrip("#-*• ").strip()
            if len(clean_s) < 6:
                continue
            low = clean_s.lower()
            score = sum(2 for kw in HIGH_SIGNAL_KEYWORDS if kw in low)
            if s.startswith("#") and not SCAFFOLD_LINE_RE.match(s):
                score += 2
            # Penalize sentences citing a DIFFERENT historical date so quoted history never becomes today's title
            cited_dates = DATE_TOKEN_RE.findall(clean_s)
            if any(d != day for d in cited_dates):
                score -= 6
            if META_MEMORY_QUERY_RE.search(clean_s):
                score -= 8
            if score > best_score:
                best_score = score
                best_sentence = clean_s

        title = best_sentence[:68] + ("..." if len(best_sentence) > 68 else "")
        decisions = [
            s.lstrip("#-*• ").strip()
            for s in sentences
            if any(cue in s.lower() for cue in DECISION_CUES)
            and not any(d != day for d in DATE_TOKEN_RE.findall(s))
        ][:5]

        summary_parts: list[str] = []
        for s in sentences[:5]:
            cleaned = s.lstrip("#-*• ").strip()
            if cleaned and cleaned not in summary_parts:
                summary_parts.append(cleaned)
        summary_text = "；".join(summary_parts)[:380]

        related_paths: list[str] = []
        for rec in cluster:
            for p in extract_paths(rec.content, rec.cwd):
                if p not in related_paths:
                    related_paths.append(p)

        entities = extract_entities(cluster)
        claims = extract_fact_claims(cluster)
        provenance = build_provenance_pointers(cluster)
        occurred_at = sorted(r.timestamp for r in cluster if r.timestamp)[-1] if cluster else f"{day}T00:00:00"

        combined_low = " ".join(sentences).lower()
        kw_hits = sum(1 for kw in HIGH_SIGNAL_KEYWORDS if kw in combined_low)
        source_turns = len(cluster)

        if claims or len(decisions) >= 1:
            event_kind = "decision"
        elif kw_hits >= 1 or source_turns >= 3 or len(related_paths) >= 2:
            event_kind = "task"
        else:
            event_kind = "discussion"

        has_user_grounding = any(r.role == "user" for r in cluster)
        confidence = round(
            min(
                0.96,
                0.55
                + (0.15 if has_user_grounding else 0.0)
                + min(0.16, 0.03 * source_turns)
                + min(0.10, 0.02 * kw_hits),
            ),
            2,
        )
        importance = min(0.98, round(0.45 + 0.08 * kw_hits + 0.04 * min(source_turns, 5), 2))

        seed = f"{day}:{index}:{cluster[0].record_id}:{title}"
        event_id = f"evt:{day}:{hashlib.sha1(seed.encode('utf-8')).hexdigest()[:10]}"

        return MemoryEvent(
            event_id=event_id,
            day=day,
            title=title,
            summary=summary_text or title,
            occurred_at=occurred_at,
            importance=importance,
            event_kind=event_kind,
            source_turns=source_turns,
            confidence=confidence,
            decisions=decisions,
            fact_claims=claims,
            entities=entities,
            related_paths=related_paths,
            provenance=provenance,
        )

    @staticmethod
    def _deduplicate_events(events: list[MemoryEvent]) -> list[MemoryEvent]:
        """Merge near-duplicate same-day events across sessions while preserving full provenance."""
        merged: list[MemoryEvent] = []
        merged_tokens: list[set[str]] = []

        for ev in events:
            ev_toks = _token_set_for_dedup(f"{ev.title} {ev.summary[:120]}")
            matched_idx: int | None = None
            for idx, existing_toks in enumerate(merged_tokens):
                if _jaccard(ev_toks, existing_toks) >= 0.72:
                    matched_idx = idx
                    break
            if matched_idx is None:
                merged.append(ev)
                merged_tokens.append(ev_toks)
            else:
                base = merged[matched_idx]
                base.source_turns += ev.source_turns
                base.importance = max(base.importance, ev.importance)
                base.confidence = round(min(0.98, max(base.confidence, ev.confidence) + 0.03), 2)
                for p in ev.provenance:
                    if not any(
                        bp.source_path == p.source_path and bp.start_line == p.start_line
                        for bp in base.provenance
                    ):
                        base.provenance.append(p)
                for ent in ev.entities:
                    if ent not in base.entities:
                        base.entities.append(ent)
                for path in ev.related_paths:
                    if path not in base.related_paths:
                        base.related_paths.append(path)
                for dec in ev.decisions:
                    if dec not in base.decisions:
                        base.decisions.append(dec)
                for cl in ev.fact_claims:
                    if cl not in base.fact_claims:
                        base.fact_claims.append(cl)
                if ev.occurred_at > base.occurred_at:
                    base.occurred_at = ev.occurred_at
        return merged


class LLMExtractor(DayExtractor):
    """LLM-powered daily extractor using L0 LLMPort with cross-session state evolution & Heuristic fallback."""

    def __init__(self, llm: LLMPort, config: SummarizationConfig | None = None) -> None:
        self.llm = llm
        self.config = config or SummarizationConfig()
        self._fallback = HeuristicExtractor(self.config)
        self._prior_context: list[dict[str, Any]] = []

    def set_prior_context(self, prior_items: list[dict[str, Any]]) -> None:
        self._prior_context = list(prior_items or [])

    def extract_day(self, day: str, records: list[RawMemoryRecord]) -> DaySummary:
        if not self.llm.is_available() or not records:
            return self._fallback.extract_day(day, records)
        try:
            return self._extract_via_llm(day, records)
        except Exception:
            return self._fallback.extract_day(day, records)

    def _extract_via_llm(self, day: str, records: list[RawMemoryRecord]) -> DaySummary:
        by_id = {r.record_id: r for r in records}
        batches = self._build_llm_batches(records, max_records=36, max_chars=14000)

        system_prompt = (
            "你是 dsh-memgraph 的工作日志与记忆提炼模型（CoALA 双层保留原则）。"
            "你会收到某一天的原始对话记录（每条包含 record_id、role、timestamp、cwd、content），以及此前已记录的近期事项 prior_open_items。\n"
            "请遵守以下原则：\n"
            "1. **禁止过度过滤日常工作**：凡是真实发生的工作与操作（写代码、改 UI、跑测试/基准、安装配置、排查报错、渲染视频、调研方案、文档编写等），"
            "即使只是阶段性操作，也要作为工作日志（task/worklog）保留下来，绝不要以“不够长期”为由丢弃！\n"
            "2. **仅过滤纯噪声与自我指涉**：只跳过纯连通性测试（如 hi/test/123）、无实质内容的寒暄、反复出现的常驻系统/方法论模板提示词，"
            "以及“盘点本机历史记忆”的元查询及其盘点回声。\n"
            "3. **保留负向约束与踩坑教训（Anti-Patterns）**：除了正向结论，还要明确记录失败原因、限制条件和“不能怎么做”（写入 decisions 或标记为 constraint）。\n"
            "4. **严格区分发言主体**：在 summary 中明确区分“用户诉求/已确认决定”与“助手执行/分析/待确认推测”。\n"
            "5. **按真实主题切分与同日原地合并**：同一会话包含多个主题时拆成独立事件；若本批记录是当天已有事件（prior_open_items 中同日条目）的延续，"
            "请在该事件上填写 \"merge_into_event_id\": \"evt:...\"，系统会将其原地合并而非重复新建碎片事件。\n"
            "6. **跨会话状态演进（ADD / UPDATE / RESOLVE）**：对照 prior_open_items，若今天修复了旧缺陷、完成了待办或推翻了旧方案，"
            "在 state_updates 中显式记录 {\"action\": \"resolve\"|\"supersede\"|\"update\", \"target_event_id\": str, "
            "\"subject\": str, \"predicate\": str, \"obj\": str, \"note\": str}。\n"
            "7. **严格绑定溯源**：每条事件必须在 record_ids 中列出它所依据的原始 record_id。\n"
            "仅返回 JSON 对象：\n"
            "{\"overview\": str, \"events\": [{\"title\": str, \"summary\": str, \"merge_into_event_id\": str|null, "
            "\"event_kind\": \"task\"|\"decision\"|\"discussion\"|\"preference\"|\"constraint\", "
            "\"importance\": float, \"decisions\": [str], \"entities\": [str], \"related_paths\": [str], "
            "\"fact_claims\": [{\"subject\": str, \"predicate\": str, \"obj\": str}], "
            "\"state_updates\": [{\"action\": \"resolve\"|\"supersede\"|\"update\", \"target_event_id\": str, "
            "\"subject\": str, \"predicate\": str, \"obj\": str, \"note\": str}], \"record_ids\": [str]}]}\n"
            "仅当本批次确实全为纯寒暄/连通性测试/模板回声时，才返回 {\"overview\": \"\", \"events\": []}。"
        )

        all_events: list[MemoryEvent] = []
        overviews: list[str] = []
        same_day_prior_ids = {
            str(item.get("event_id"))
            for item in self._prior_context
            if item.get("day") == day and item.get("event_id")
        }

        for batch in batches:
            payload: dict[str, Any] = {
                "day": day,
                "records": [
                    {
                        "record_id": r.record_id,
                        "role": r.role,
                        "timestamp": r.timestamp,
                        "session_id": r.session_id,
                        "cwd": r.cwd,
                        "content": r.content[:800],
                    }
                    for r in batch
                ],
            }
            if self._prior_context:
                payload["prior_open_items"] = self._prior_context[:24]
            if all_events:
                payload["earlier_batches_today"] = [
                    {"event_id": e.event_id, "title": e.title, "summary": e.summary[:160]}
                    for e in all_events[-6:]
                ]
            with llm_usage_layer("L1A_summarization"):
                parsed: dict[str, Any] = self.llm.complete_json(system_prompt, payload)
            ov = str(parsed.get("overview") or "").strip()
            if ov:
                overviews.append(ov)

            for item in parsed.get("events", []):
                if not isinstance(item, dict):
                    continue
                ref_records = [by_id[rid] for rid in item.get("record_ids", []) if rid in by_id] or batch
                provenance = build_provenance_pointers(ref_records)
                occurred_at = sorted(r.timestamp for r in ref_records if r.timestamp)[-1]
                paths = list(item.get("related_paths", []))
                for rec in ref_records:
                    for p in extract_paths(rec.content, rec.cwd):
                        if p not in paths:
                            paths.append(p)
                claims = [
                    FactClaim(
                        subject=str(c["subject"]),
                        predicate=str(c["predicate"]),
                        obj=str(c["obj"]),
                        occurred_at=occurred_at,
                    )
                    for c in item.get("fact_claims", [])
                    if isinstance(c, dict) and c.get("subject") and c.get("predicate") and c.get("obj")
                ]
                decisions = [str(d) for d in item.get("decisions", []) if str(d).strip()]
                for upd in item.get("state_updates", []):
                    if not isinstance(upd, dict):
                        continue
                    action = str(upd.get("action") or "update").strip().lower()
                    target_eid = str(upd.get("target_event_id") or "").strip()
                    subj = str(upd.get("subject") or target_eid or "").strip()
                    pred = str(upd.get("predicate") or "status").strip()
                    obj_val = str(upd.get("obj") or action).strip()
                    note = str(upd.get("note") or "").strip()
                    if subj and pred and obj_val:
                        claims.append(
                            FactClaim(
                                subject=subj,
                                predicate=pred,
                                obj=obj_val,
                                occurred_at=occurred_at,
                            )
                        )
                    tag = f"[状态演进:{action}" + (f" {target_eid}" if target_eid else "") + "]"
                    line = f"{tag} {note or f'{subj} {pred} -> {obj_val}'}"
                    if line not in decisions:
                        decisions.append(line)
                title = str(item.get("title") or "").strip()
                summary = str(item.get("summary") or "").strip()
                if not title and not summary:
                    continue
                title = title or summary[:64]
                kind = str(item.get("event_kind") or "task").strip().lower()
                if kind not in {"task", "decision", "discussion", "preference", "constraint"}:
                    kind = "task"
                merge_target = str(item.get("merge_into_event_id") or "").strip()
                if merge_target and (
                    merge_target in same_day_prior_ids
                    or any(e.event_id == merge_target for e in all_events)
                ):
                    event_id = merge_target
                else:
                    idx = len(all_events) + 1
                    seed = f"{day}:{idx}:{title}:{ref_records[0].record_id}"
                    event_id = f"evt:{day}:{hashlib.sha1(seed.encode('utf-8')).hexdigest()[:10]}"
                all_events.append(
                    MemoryEvent(
                        event_id=event_id,
                        day=day,
                        title=title,
                        summary=summary or title,
                        occurred_at=occurred_at,
                        importance=max(0.0, min(1.0, float(item.get("importance", 0.75)))),
                        event_kind=kind,
                        source_turns=len(ref_records),
                        confidence=float(item.get("confidence", 0.85)),
                        decisions=decisions,
                        fact_claims=claims,
                        entities=[str(e) for e in item.get("entities", []) if str(e).strip()],
                        related_paths=paths,
                        provenance=provenance,
                    )
                )

        events = all_events[: self.config.max_events_per_day]
        events.sort(key=lambda e: (-e.importance, e.event_id))
        overview = (
            "；".join(overviews)[:360]
            if overviews
            else (
                f"{day} 共梳理 {len(events)} 件工作记录"
                if events
                else f"{day} 共扫描 {len(records)} 条原始会话记录，经筛选未生成工作事件（可能为轻量交互或尚未同步；如需核实请查阅源文件或工作区产物）。"
            )
        )
        return DaySummary(
            day=day,
            overview=overview,
            events=events,
            source_files=sorted({r.source_path for r in records}),
            record_count=len(records),
        )

    @staticmethod
    def _build_llm_batches(
        records: list[RawMemoryRecord],
        *,
        max_records: int = 36,
        max_chars: int = 14000,
    ) -> list[list[RawMemoryRecord]]:
        """Group records by session while keeping each LLM call within a safe context budget."""
        batches: list[list[RawMemoryRecord]] = []
        current: list[RawMemoryRecord] = []
        current_chars = 0
        current_sess: str | None = None

        for rec in records:
            rec_chars = min(len(rec.content), 800) + 120
            sess_changed = current and rec.session_id and current_sess and rec.session_id != current_sess
            if current and (
                len(current) >= max_records
                or current_chars + rec_chars > max_chars
                or (sess_changed and len(current) >= 12)
            ):
                batches.append(current)
                current = []
                current_chars = 0
            current.append(rec)
            current_chars += rec_chars
            if rec.session_id:
                current_sess = rec.session_id

        if current:
            batches.append(current)
        return batches
