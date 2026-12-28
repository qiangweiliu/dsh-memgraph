"""L1A: Pluggable daily extractors (zero-dep Heuristic + LLMPort-backed LLM extractor)."""

from __future__ import annotations

import hashlib
import re
from abc import abstractmethod
from collections import defaultdict
from typing import Any

from dsh_memgraph.domain.config import SummarizationConfig
from dsh_memgraph.domain.models import DaySummary, FactClaim, MemoryEvent, RawMemoryRecord
from dsh_memgraph.domain.ports import DayExtractorPort, LLMPort
from dsh_memgraph.ingestion.summarization.provenance import build_provenance_pointers


WIN_PATH_RE = re.compile(r"[A-Za-z]:\\(?:[^\\/:*?\"<>|\r\n\s,，。;；]+\\?)+")
POSIX_PATH_RE = re.compile(r"(?<!\w)(?:/[A-Za-z0-9._-]+){2,}")
REL_PATH_RE = re.compile(r"(?<!\w)(?:workspaces|src|app|packages|services|docs|tests|scripts|config)/[A-Za-z0-9._/-]+")
BACKTICK_RE = re.compile(r"`([^`]{2,48})`")
HASHTAG_RE = re.compile(r"#([A-Za-z0-9_\-\u4e00-\u9fff]{2,32})")
TECH_TOKEN_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_.-]{2,32}\b")

# Lightweight semantic claim patterns for offline bi-temporal fact tracking
CLAIM_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # e.g., "alpha-api 缓存从 Redis 迁移到 Valkey" / "alpha-api 缓存改为 Valkey"
    (
        re.compile(
            r"(?P<subj>[A-Za-z0-9_-]{3,32})[^。\n]{0,24}?(?:缓存|cache)[^。\n]{0,16}?(?:迁移到|迁移至|改为|切换为|切换到|选用|采用|使用|引入|uses?|switched to)\s*`?(?P<obj>[A-Za-z0-9_.-]{2,32})`?",
            re.IGNORECASE,
        ),
        "uses_cache",
    ),
    # e.g., "beta-billing 数据库选用 PostgreSQL" / "beta-billing storage uses SQLite"
    (
        re.compile(
            r"(?P<subj>[A-Za-z0-9_-]{3,32})[^。\n]{0,24}?(?:数据库|存储|database|storage|db)[^。\n]{0,16}?(?:迁移到|迁移至|改为|切换为|选用|采用|使用|uses?|switched to)\s*`?(?P<obj>[A-Za-z0-9_.-]{2,32})`?",
            re.IGNORECASE,
        ),
        "uses_database",
    ),
    # Generic "将 X 改为 Y" / "X switched to Y"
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
            if len(t) >= 2:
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


class HeuristicExtractor(DayExtractor):
    """Zero-dependency offline daily event & fact-claim extractor."""

    def __init__(self, config: SummarizationConfig | None = None) -> None:
        self.config = config or SummarizationConfig()

    def extract_day(self, day: str, records: list[RawMemoryRecord]) -> DaySummary:
        filtered = [r for r in records if len(r.content.strip()) >= self.config.min_record_chars]
        if not filtered:
            return DaySummary(
                day=day,
                overview=f"{day} 无有效原始记忆记录。",
                events=[],
                source_files=sorted({r.source_path for r in records}),
                record_count=len(records),
            )

        clusters = self._cluster_records(filtered)
        events = [
            self._extract_cluster(day, idx, cluster)
            for idx, cluster in enumerate(clusters[: self.config.max_events_per_day], start=1)
        ]
        events.sort(key=lambda e: (-e.importance, e.event_id))
        top_titles = [e.title for e in events[:4]]
        overview = (
            f"{day} 共梳理 {len(events)} 件重要事件（源自 {len(filtered)} 条原始记录）："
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
    def _extract_cluster(day: str, index: int, cluster: list[RawMemoryRecord]) -> MemoryEvent:
        combined = "\n".join(r.content for r in cluster)
        sentences = [s.strip() for s in re.split(r"[\n。！？!?]+", combined) if len(s.strip()) >= 6]

        best_sentence = sentences[0] if sentences else cluster[0].content.strip()
        best_score = -1
        for s in sentences:
            low = s.lower()
            score = sum(2 for kw in HIGH_SIGNAL_KEYWORDS if kw in low)
            if s.startswith("#"):
                score += 3
            if score > best_score:
                best_score = score
                best_sentence = s.lstrip("#").strip()

        title = best_sentence[:68] + ("..." if len(best_sentence) > 68 else "")
        decisions = [
            s.lstrip("#").strip()
            for s in sentences
            if any(cue in s.lower() for cue in DECISION_CUES)
        ][:5]

        summary_parts: list[str] = []
        for s in sentences[:4]:
            cleaned = s.lstrip("#").strip()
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

        low_all = combined.lower()
        kw_hits = sum(1 for kw in HIGH_SIGNAL_KEYWORDS if kw in low_all)
        importance = min(0.98, round(0.45 + 0.08 * kw_hits + 0.04 * min(len(cluster), 5), 2))

        seed = f"{day}:{index}:{cluster[0].record_id}:{title}"
        event_id = f"evt:{day}:{hashlib.sha1(seed.encode('utf-8')).hexdigest()[:10]}"

        return MemoryEvent(
            event_id=event_id,
            day=day,
            title=title,
            summary=summary_text or title,
            occurred_at=occurred_at,
            importance=importance,
            decisions=decisions,
            fact_claims=claims,
            entities=entities,
            related_paths=related_paths,
            provenance=provenance,
        )


class LLMExtractor(DayExtractor):
    """LLM-powered daily extractor using L0 LLMPort with automatic Heuristic fallback."""

    def __init__(self, llm: LLMPort, config: SummarizationConfig | None = None) -> None:
        self.llm = llm
        self.config = config or SummarizationConfig()
        self._fallback = HeuristicExtractor(self.config)

    def extract_day(self, day: str, records: list[RawMemoryRecord]) -> DaySummary:
        if not self.llm.is_available() or not records:
            return self._fallback.extract_day(day, records)
        try:
            return self._extract_via_llm(day, records)
        except Exception:
            return self._fallback.extract_day(day, records)

    def _extract_via_llm(self, day: str, records: list[RawMemoryRecord]) -> DaySummary:
        by_id = {r.record_id: r for r in records}
        payload = {
            "day": day,
            "records": [
                {
                    "record_id": r.record_id,
                    "timestamp": r.timestamp,
                    "session_id": r.session_id,
                    "cwd": r.cwd,
                    "tags": list(r.tags),
                    "content": r.content[:600],
                }
                for r in records[:80]
            ],
        }
        system_prompt = (
            "你是 dsh-memgraph L1A 总结子层引擎。请根据单日原始记忆提炼重要事件与结构化事实声明，"
            "严格返回 JSON: {\"overview\": str, \"events\": [{\"title\": str, \"summary\": str, "
            "\"importance\": float, \"decisions\": [str], \"entities\": [str], \"related_paths\": [str], "
            "\"fact_claims\": [{\"subject\": str, \"predicate\": str, \"obj\": str}], \"record_ids\": [str]}]}。"
        )
        parsed: dict[str, Any] = self.llm.complete_json(system_prompt, payload)
        events: list[MemoryEvent] = []
        for idx, item in enumerate(parsed.get("events", [])[: self.config.max_events_per_day], start=1):
            ref_records = [by_id[rid] for rid in item.get("record_ids", []) if rid in by_id] or records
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
            if not claims:
                claims = extract_fact_claims(ref_records)
            title = str(item.get("title") or f"{day} 事件 {idx}")
            seed = f"{day}:{idx}:{title}"
            event_id = f"evt:{day}:{hashlib.sha1(seed.encode('utf-8')).hexdigest()[:10]}"
            events.append(
                MemoryEvent(
                    event_id=event_id,
                    day=day,
                    title=title,
                    summary=str(item.get("summary") or title),
                    occurred_at=occurred_at,
                    importance=float(item.get("importance", 0.75)),
                    decisions=[str(d) for d in item.get("decisions", [])],
                    fact_claims=claims,
                    entities=[str(e) for e in item.get("entities", [])],
                    related_paths=paths,
                    provenance=provenance,
                )
            )
        return DaySummary(
            day=day,
            overview=str(parsed.get("overview") or f"{day} 共梳理 {len(events)} 件重要事件"),
            events=events,
            source_files=sorted({r.source_path for r in records}),
            record_count=len(records),
        )
