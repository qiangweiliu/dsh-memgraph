"""L1A: Pluggable daily extractors with A-MAC/CoALA-inspired Admission Write Gate & Deduplication."""

from __future__ import annotations

import hashlib
import re
from abc import abstractmethod
from collections import defaultdict
from datetime import date, datetime, timedelta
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
    "决定", "采用", "确定", "改为", "改用", "选用", "最终", "结论", "方案", "切换为", "迁移至", "迁移到",
    "decided", "chose", "switched to", "migrated to", "will use", "conclusion", "agreed",
)

NEGATIVE_CONSTRAINT_RE = re.compile(
    r"(?:以后别|以后不要|不要再|千万别|切勿|禁止|不要擅自|别自动|这个方向不对|别这样|不要这么做|别再|不要直接"
    r"|never\s+|don't\s+ever|stop\s+doing|wrong\s+direction|do\s+not\s+auto)",
    re.IGNORECASE,
)
PREFERENCE_CUE_RE = re.compile(
    r"(?:以后都|以后请|默认用|默认使用|我习惯|偏好|统一用|一律用|保持简洁|请始终"
    r"|always\s+use|i\s+prefer|by\s+default)",
    re.IGNORECASE,
)
PITFALL_CUE_RE = re.compile(
    r"(?:报错|失败|踩坑|进坑|避坑|超时|不生效|冲突|异常|错误|回滚|走不通|死锁|泄漏|阻塞|403|404|500|->\s*ERROR"
    r"|error|failed|exception|timeout|blocked|workaround|traceback)",
    re.IGNORECASE,
)
PROCESS_STEP_CUE_RE = re.compile(
    r"(?:尝试|试了|排查|定位到|改用|改为|调整为|调大|调小|参数|配置为|设为|切换|重试|验证|通过|第一步|第二步|->\s*OK"
    r"|tried|switched|tuned|configured|verified|fallback)",
    re.IGNORECASE,
)
PARAM_ADJUST_RE = re.compile(
    r"(?:\b\d+\s*(?:ms|s|sec|mb|gb|kb|px|hz|port)\b|(?:端口|超时|阈值|并发|连接池|缓存|步长|参数|批次)[^\n]{0,16}\d+)",
    re.IGNORECASE,
)
FORESIGHT_CUE_RE = re.compile(
    r"(?:下次(?:记得|要|再|发布前)|回头再|待办|后续(?:计划|需要|再|记得)|下周(?:再|要|记得)|明天(?:再|要|记得)|"
    r"发布前(?:记得|需要|要)|TODO[:：]|\bnext\s+time\b|\bremind\s+me\b|\bfollow\s+up\b|\bto\s+do\b)",
    re.IGNORECASE,
)
VAGUE_COREF_RE = re.compile(r"(那个脚本|这个脚本|那个文件|这个文件|那个项目|这个项目|刚才那个|that\s+script|that\s+file|that\s+project)", re.IGNORECASE)
_REL_DAY_OFFSETS: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"前天(?!\(\d{4}-)"), -2),
    (re.compile(r"昨天(?!\(\d{4}-)"), -1),
    (re.compile(r"明天(?!\(\d{4}-)"), 1),
    (re.compile(r"后天(?!\(\d{4}-)"), 2),
    (re.compile(r"\byesterday\b(?!\s*\(\d{4}-)", re.IGNORECASE), -1),
    (re.compile(r"\btomorrow\b(?!\s*\(\d{4}-)", re.IGNORECASE), 1),
]


def normalize_semantic_text(
    text: str,
    *,
    day: str,
    known_paths: list[str] | None = None,
    known_entities: list[str] | None = None,
) -> str:
    """SimpleMem-inspired semantic lossless compression:
    1. Anchor relative day words ('昨天', '明天', 'yesterday', 'tomorrow') to absolute ISO dates;
    2. Disambiguate vague coreferences ('那个脚本', '这个文件') using episode-local concrete referents.
    """
    out = text
    try:
        ref_date = date.fromisoformat(day[:10])
    except ValueError:
        ref_date = None
    if ref_date is not None:
        for pat, offset in _REL_DAY_OFFSETS:
            target_iso = (ref_date + timedelta(days=offset)).isoformat()
            out = pat.sub(lambda m, iso=target_iso: f"{m.group(0)}({iso})", out)

    # Disambiguate vague file/script/project pronouns using concrete filenames/entities from the same episode
    if VAGUE_COREF_RE.search(out):
        concrete_file = ""
        for p in (known_paths or []):
            base = p.replace("\\", "/").rsplit("/", 1)[-1]
            if "." in base and len(base) <= 48:
                concrete_file = base
                break
        if not concrete_file:
            for ent in (known_entities or []):
                if "." in ent and len(ent) <= 48:
                    concrete_file = ent
                    break
        concrete_proj = (known_entities or [""])[0] if known_entities else ""

        def _resolve_ref(m: re.Match[str]) -> str:
            tok = m.group(0)
            low = tok.lower()
            if ("项目" in tok or "project" in low) and concrete_proj and concrete_proj.lower() not in out.lower():
                return f"{tok}[{concrete_proj}]"
            if ("脚本" in tok or "文件" in tok or "script" in low or "file" in low) and concrete_file and concrete_file.lower() not in out.lower():
                return f"{tok}[{concrete_file}]"
            if concrete_file and concrete_file.lower() not in out.lower():
                return f"{tok}[{concrete_file}]"
            return tok

        out = VAGUE_COREF_RE.sub(_resolve_ref, out, count=2)
    return out


def extract_foresight_items(tagged_sentences: list[tuple[str, str]], *, day: str) -> list[str]:
    """EverMemOS Foresight: extract time-bounded pending commitments / reminders from user turns."""
    items: list[str] = []
    for role, s in tagged_sentences:
        if role != "user":
            continue
        if not FORESIGHT_CUE_RE.search(s):
            continue
        cleaned = normalize_semantic_text(s.lstrip("#-*• ").strip(), day=day)[:160]
        if cleaned and cleaned not in items:
            items.append(cleaned)
        if len(items) >= 4:
            break
    return items


def classify_memory_layer(
    event_kind: str,
    *,
    pitfalls: list[str],
    decisions: list[str],
    process_steps: list[str],
    fact_claims: list[FactClaim],
) -> str:
    """Map an event into Cognitive Memory Taxonomy: procedural | semantic | episodic."""
    if event_kind == "constraint" or (pitfalls and (decisions or process_steps)):
        return "procedural"
    if event_kind in {"preference", "decision"} or bool(fact_claims):
        return "semantic"
    return "episodic"

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "have", "has",
    "was", "were", "are", "not", "but", "can", "will", "should", "about", "today",
    "user", "assistant", "system", "http", "https", "true", "false", "none", "null",
    "src", "docs", "workspaces", "services",
    "let", "now", "here", "then", "also", "just", "only", "still", "note", "step",
    "item", "line", "file", "code", "loop", "build", "box", "use", "used", "uses",
    "get", "set", "new", "old", "all", "one", "two", "see", "yes", "may", "need",
    "want", "make", "work", "time", "part", "case", "type", "mode", "list", "data",
    "text", "info", "next", "last", "first", "run", "running", "check", "found",
    "output", "input", "result", "error", "warning", "status", "value", "name",
    "path", "dir", "root", "test", "tests", "done", "ok", "yes", "please",
}

INVALID_CLAIM_TERMS = STOPWORDS | {
    "blocking", "non-blocking", "token-based", "default", "standard", "custom",
    "local", "global", "current", "existing", "previous", "simple", "direct",
    "function", "method", "class", "module", "script", "command", "query",
    "process", "thread", "window", "screen", "message", "event", "record",
}

LINE_NUMBER_TOKEN_RE = re.compile(r"^L\d+(?:-L?\d+)?$", re.IGNORECASE)
VALID_ENTITY_CHARS_RE = re.compile(r"[A-Za-z\u4e00-\u9fff]")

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
    r"(?:dsh\s*)?(?:在)?(?:当前|这个|这台|本机)\s*(?:pc|电脑|机器)\s*(?:上)?\s*(?:完成了|做过|做了|干了)(?:哪些|那些|什么)?(?:工作|任务|事情|事)?"
    r"|dsh\s*(?:在)?(?:当前|这个|这台|本机)?\s*(?:pc|电脑|机器)?\s*(?:上)?(?:完成了|做过|做了)(?:哪些|那些|什么)(?:工作|任务)"
    r"|(?:今天|昨天|前天|最近\d*天?|本周|上周)\s*(?:完成了|做过|做了|干了)(?:哪些|那些|什么)(?:任务|工作|事情|事)?"
    r"|查(?:一下|看|找)?(?:本机|历史|之前的)?(?:任务|记忆|记录)"
    r"|(?:记忆图谱插件|全局记忆插件|记忆图谱|记忆插件).*(?:负面|正面|优缺点|影响|作用|怎么样|评价)"
    r"|(?:what|which)\s+(?:tasks?|work|projects?)\s+(?:did\s+)?(?:dsh|you|we|i)\s+(?:do|complete|finish)"
    r")",
    re.IGNORECASE,
)
SELF_ECHO_PHRASES = (
    "<dsh-memgraph-memory>",
    "<dsh-memgraph-memory ",
    "根据本机 DSH 会话历史记忆图谱",
    "根据本机记忆图谱",
    "根据本机的记忆图谱",
    "根据本机记忆库",
    "根据本机记忆",
    "根据本机图谱",
    "根据记忆图谱",
    "记忆图谱记录",
    "我是 Agnes-",
    "由 Sapiens AI 开发",
    "已被写门控自动过滤",
    "连通性测试或元查询",
    "没有查到实质性任务记录",
    "memory_recall_audit",
    "memory_graph_stats",
    "[id=evt:",
    "[反确认偏误约束]",
    "关于记忆的元记忆",
    "自引用链",
    "dsh-memgraph 全局记忆图谱",
    "我没有访问你本地PC",
    "我没有访问你本地 PC",
    "无法访问你本地PC",
    "无法访问你本地 PC",
    "当前记忆图谱中未检索到",
    "No substantive task has been started",
    "connectivity/smoke-test",
)


def classify_source_origin(records: list[RawMemoryRecord], requested: str | None = None) -> str:
    """Physically separate user-grounded facts from objective tool logs and pure agent outputs.

    Guardrail: if no real `user` record backs the event, it can NEVER be labeled `user_fact`.
    """
    roles = {r.role for r in records if r.content.strip()}
    has_user = "user" in roles
    has_tool = "tool" in roles
    req = (requested or "").strip().lower()
    if req in {"user_fact", "tool_log", "agent_output"}:
        if req == "user_fact" and not has_user:
            return "tool_log" if has_tool else "agent_output"
        return req
    if has_user:
        return "user_fact"
    if has_tool:
        return "tool_log"
    return "agent_output"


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
            cleaned = match.strip("`'\"()[]<>（）【】《》“”‘’").rstrip(".,;:!?)]}'\"`）】，。；：！？》”’")
            if cleaned and cleaned not in paths:
                paths.append(cleaned)
    return paths


_MD_INLINE_RE = re.compile(r"\*\*([^*]+)\*\*|__([^_]+)__|`([^`]+)`")
_COMMIT_BULLET_RE = re.compile(r"^[0-9a-f]{7,10}\b")


def _sanitize_slot_sentence(raw: str, max_len: int = 120) -> str:
    """Clean markdown wrappers and normalize concise structured slot text (decisions/pitfalls/process_steps)."""
    text = _clean_title_prefix(raw) or raw.lstrip("#-*•> ").strip()
    text = _MD_INLINE_RE.sub(lambda m: m.group(1) or m.group(2) or m.group(3) or "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        cut = text[:max_len]
        for sep in ("。", "；", ";", "，", ",", " "):
            idx = cut.rfind(sep)
            if idx >= max_len // 2:
                cut = cut[:idx]
                break
        text = cut.rstrip(".,;:，。；： ") + "..."
    return text


def _is_valid_entity_token(raw: str) -> bool:
    token = raw.strip().strip(".,;:!?\"'()[]{}")
    if len(token) < 2 or len(token) > 36:
        return False
    if "," in token or " " in token or "\t" in token:
        return False
    if not VALID_ENTITY_CHARS_RE.search(token):
        return False
    if LINE_NUMBER_TOKEN_RE.match(token):
        return False
    low = token.lower()
    if low in STOPWORDS or low.startswith("202"):
        return False
    if low in {"dsh-session", "user", "assistant", "compaction", "tool", "error", "ok"}:
        return False
    return True


def extract_entities(records: list[RawMemoryRecord]) -> list[str]:
    counts: dict[str, int] = defaultdict(int)
    for rec in records:
        for tag in rec.tags:
            t = tag.strip()
            if _is_valid_entity_token(t):
                counts[t] += 3
        for m in BACKTICK_RE.findall(rec.content):
            token = m.strip()
            if "/" not in token and "\\" not in token and _is_valid_entity_token(token):
                counts[token] += 3
        for m in HASHTAG_RE.findall(rec.content):
            if _is_valid_entity_token(m):
                counts[m] += 3
        for m in TECH_TOKEN_RE.findall(rec.content):
            if not _is_valid_entity_token(m):
                continue
            if any(c.isupper() for c in m[1:]) or "_" in m or "-" in m or "." in m:
                counts[m] += 2
            elif m.isupper() and len(m) >= 2:
                counts[m] += 2
            else:
                counts[m] += 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))
    return [k for k, score in ranked if score >= 2][:14]


def _is_valid_claim_term(term: str, *, require_tech_shape: bool = False) -> bool:
    cleaned = term.strip().strip("`.,;:!?\"'()[]{}")
    if len(cleaned) < 2 or len(cleaned) > 36:
        return False
    low = cleaned.lower()
    if low in INVALID_CLAIM_TERMS or low.startswith("202"):
        return False
    if LINE_NUMBER_TOKEN_RE.match(cleaned):
        return False
    if require_tech_shape:
        # Avoid capturing generic lowercase English prose ("loop uses PeekMessage", "now uses blocking")
        has_tech_shape = (
            any(ch in cleaned for ch in ("-", "_", ".", "/"))
            or any(c.isupper() for c in cleaned)
            or any(c.isdigit() for c in cleaned)
        )
        if not has_tech_shape:
            return False
    return True


def extract_fact_claims(cluster: list[RawMemoryRecord]) -> list[FactClaim]:
    claims: list[FactClaim] = []
    seen: set[tuple[str, str, str]] = set()
    for rec in cluster:
        for pattern, predicate in CLAIM_PATTERNS:
            for match in pattern.finditer(rec.content):
                subj = match.group("subj").strip().strip("`.,;:!?\"'()[]{}")
                obj = match.group("obj").strip().strip("`.,;:!?\"'()[]{}")
                require_shape = predicate == "uses_tech"
                if not _is_valid_claim_term(subj, require_tech_shape=require_shape):
                    continue
                if not _is_valid_claim_term(obj, require_tech_shape=False):
                    continue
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


TITLE_BOILERPLATE_PREFIX_RE = re.compile(
    r"^(?:User\s*\([^)]*\)\s*:\s*|Assistant\s*:\s*|先说结论[：:]\s*|好的[，,。！!]?\s*|收到[，,。！!]?\s*|按\s*Skill\s*规则[，,]?\s*)",
    re.IGNORECASE,
)


def _parse_iso_seconds(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _clean_title_prefix(text: str) -> str:
    cleaned = text.lstrip("#-*• ").strip().strip('"“”')
    cleaned = TITLE_BOILERPLATE_PREFIX_RE.sub("", cleaned).strip().strip('"“”')
    return cleaned


def _split_session_into_episodes(
    session_recs: list[RawMemoryRecord],
    *,
    time_gap_seconds: float = 1200.0,
    max_records_per_episode: int = 10,
) -> list[list[RawMemoryRecord]]:
    """Segment a long session chronologically into fine-grained event-level episodes.

    Splits on:
    1. Idle time gap >= 20 minutes (once current episode has >= 2 records);
    2. Clear topic shift on a new user turn (token Jaccard < 0.12 when episode has >= 2 user turns or >= 6 records);
    3. Episode window ceiling (>= 10 records) when a new user turn begins.
    """
    ordered = sorted(session_recs, key=lambda r: (r.timestamp or "", r.start_line or 0))
    if len(ordered) <= 3:
        return [ordered]

    episodes: list[list[RawMemoryRecord]] = []
    cur: list[RawMemoryRecord] = []
    cur_user_tokens: set[str] = set()
    cur_user_turns = 0
    last_ts: float | None = None

    for rec in ordered:
        rec_ts = _parse_iso_seconds(rec.timestamp)
        should_split = False

        if cur:
            if last_ts is not None and rec_ts is not None and (rec_ts - last_ts) >= time_gap_seconds and len(cur) >= 2:
                should_split = True
            elif rec.role == "user":
                rec_toks = _token_set_for_dedup(rec.content[:240])
                if len(cur) >= max_records_per_episode:
                    should_split = True
                elif (cur_user_turns >= 2 or len(cur) >= 6) and len(rec_toks) >= 3 and len(cur_user_tokens) >= 3:
                    if _jaccard(rec_toks, cur_user_tokens) < 0.12:
                        should_split = True

        if should_split:
            episodes.append(cur)
            cur = []
            cur_user_tokens = set()
            cur_user_turns = 0

        cur.append(rec)
        if rec.role == "user":
            cur_user_turns += 1
            cur_user_tokens |= _token_set_for_dedup(rec.content[:240])
        if rec_ts is not None:
            last_ts = rec_ts

    if cur:
        episodes.append(cur)
    return episodes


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

        # Promote implicit user preferences / negative constraints spoken mid-task into standing decay-exempt rules
        existing_standing = {e.title for e in raw_events if e.event_kind in {"preference", "constraint"}}
        standing_rules = self._extract_implicit_standing_rules(day, filtered, existing_standing)
        raw_events.extend(standing_rules)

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
        """Orthogonal Deny-First Write Gate:
        1. Hard-deny pure smoke tests, pure meta-memory read/critique queries, and pure self-echoes FIRST
           (never overridden by `memory_*` tools or session paths quoted inside assistant replies).
        2. Admit real work, implicit user preferences/constraints, non-memory tool executions, and param tweaks.
        """
        user_recs = [r for r in cluster if r.role == "user"]
        user_texts = [r.content.strip() for r in user_recs if r.content.strip()]
        non_memory_tool_exec = any(
            r.role == "tool"
            and r.content.strip()
            and "[Tool Observation: memory_" not in r.content
            for r in cluster
        )

        # 1. HARD DENY: pure meta-memory read/evaluation queries (e.g. "今天做了什么", "在这个pc上做过什么", "记忆插件负面作用")
        if user_texts and all(META_MEMORY_QUERY_RE.search(t) for t in user_texts) and not non_memory_tool_exec:
            return False

        # 2. HARD DENY: pure smoke-test / connectivity ping sessions
        if user_texts and all(TRIVIAL_SMOKE_RE.match(t) for t in user_texts) and not non_memory_tool_exec:
            return False

        # 3. HARD DENY: assistant-only clusters whose sentences are all memory-echo / scaffold boilerplate
        if not user_texts and not non_memory_tool_exec:
            if all(any(p in r.content for p in SELF_ECHO_PHRASES) for r in cluster if r.content.strip()):
                return False

        # 4. ADMIT: implicit user preferences, negative corrective constraints, concrete tool execution, or param tweaks
        has_implicit_rule = any(
            NEGATIVE_CONSTRAINT_RE.search(t) or PREFERENCE_CUE_RE.search(t)
            for t in user_texts
        )
        has_user_param_or_path = any(
            PARAM_ADJUST_RE.search(r.content) or bool(extract_paths(r.content))
            for r in user_recs
        )
        if has_implicit_rule or non_memory_tool_exec or has_user_param_or_path:
            return True

        # 5. Ensure at least one substantive non-scaffold, non-echo sentence survives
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
    def _extract_implicit_standing_rules(
        day: str,
        records: list[RawMemoryRecord],
        existing_standing_titles: set[str],
    ) -> list[MemoryEvent]:
        """Extract standalone decay-exempt preference/constraint events from casual mid-task user corrections."""
        rules: list[MemoryEvent] = []
        seen_norm: set[str] = {t.lower() for t in existing_standing_titles}
        for rec in records:
            if rec.role != "user":
                continue
            for raw_s in re.split(r"[\n。！？!?]+", rec.content):
                cleaned = _clean_title_prefix(raw_s)
                if len(cleaned) < 6 or len(cleaned) > 160:
                    continue
                if _is_scaffold_or_echo_sentence(cleaned) or META_MEMORY_QUERY_RE.search(cleaned):
                    continue
                is_constraint = bool(NEGATIVE_CONSTRAINT_RE.search(cleaned))
                is_pref = bool(PREFERENCE_CUE_RE.search(cleaned))
                if not (is_constraint or is_pref):
                    continue
                title = cleaned[:68] + ("..." if len(cleaned) > 68 else "")
                if title.lower() in seen_norm:
                    continue
                seen_norm.add(title.lower())
                kind = "constraint" if is_constraint else "preference"
                seed = f"{day}:rule:{kind}:{rec.record_id}:{title}"
                rules.append(
                    MemoryEvent(
                        event_id=f"evt:{day}:{hashlib.sha1(seed.encode('utf-8')).hexdigest()[:10]}",
                        day=day,
                        title=title,
                        summary=normalize_semantic_text(cleaned, day=day),
                        occurred_at=rec.timestamp or f"{day}T00:00:00",
                        importance=0.92 if is_constraint else 0.90,
                        event_kind=kind,
                        memory_layer="procedural" if is_constraint else "semantic",
                        source_origin="user_fact",
                        mem_cube_scope="user",
                        source_turns=1,
                        confidence=0.94 if is_constraint else 0.92,
                        decisions=[cleaned],
                        pitfalls=[cleaned] if is_constraint else [],
                        entities=extract_entities([rec]),
                        related_paths=extract_paths(rec.content, rec.cwd),
                        provenance=build_provenance_pointers([rec]),
                    )
                )
                if len(rules) >= 6:
                    return rules
        return rules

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
        episodes: list[list[RawMemoryRecord]] = []
        for k in order:
            episodes.extend(_split_session_into_episodes(grouped[k]))
        return episodes

    @staticmethod
    def _extract_cluster(day: str, index: int, cluster: list[RawMemoryRecord]) -> MemoryEvent | None:
        # Prioritize user utterances first so titles reflect the actual user goal rather than assistant boilerplate
        ordered_recs = sorted(cluster, key=lambda r: (0 if r.role == "user" else 1 if r.role == "summary" else 2, r.timestamp))
        tagged_sentences: list[tuple[str, str]] = []
        for rec in ordered_recs:
            for raw_s in re.split(r"[\n。！？!?]+", rec.content):
                cleaned = raw_s.strip()
                if len(cleaned) < 6:
                    continue
                if _is_scaffold_or_echo_sentence(cleaned):
                    continue
                if TRIVIAL_SMOKE_RE.match(cleaned):
                    continue
                tagged_sentences.append((rec.role, cleaned))

        if not tagged_sentences:
            return None

        sentences = [s for _, s in tagged_sentences]
        best_sentence = _clean_title_prefix(tagged_sentences[0][1]) or tagged_sentences[0][1].lstrip("#-*• ").strip()
        best_score = -999
        for role, s in tagged_sentences:
            clean_s = _clean_title_prefix(s)
            if len(clean_s) < 6:
                continue
            low = clean_s.lower()
            score = sum(2 for kw in HIGH_SIGNAL_KEYWORDS if kw in low)
            # Strongly favor actual user prompts for event titles over verbose assistant narration
            if role == "user":
                score += 6
            elif role == "tool":
                score -= 2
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
        decisions: list[str] = []
        for role, s in tagged_sentences:
            if any(d != day for d in DATE_TOKEN_RE.findall(s)):
                continue
            if not any(cue in s.lower() for cue in DECISION_CUES):
                continue
            # Avoid classifying transient tool/inspection narration ("我改用静态检查") as an architectural decision
            if role == "assistant" and re.search(r"我改用|先看看|接下来跑|让我再确认", s):
                continue
            cleaned_d = _sanitize_slot_sentence(s, max_len=120)
            if cleaned_d and cleaned_d not in decisions and len(decisions) < 5:
                decisions.append(cleaned_d)

        pitfalls: list[str] = []
        process_steps: list[str] = []
        for role, s in tagged_sentences:
            if any(d != day for d in DATE_TOKEN_RE.findall(s)):
                continue
            cleaned_s = _sanitize_slot_sentence(s, max_len=120)
            if not cleaned_s:
                continue
            is_commit_row = bool(_COMMIT_BULLET_RE.match(cleaned_s))
            if (role == "tool" and "-> ERROR" in s) or (
                PITFALL_CUE_RE.search(cleaned_s)
                and not is_commit_row
                and len(s.strip()) <= 200
            ):
                if cleaned_s not in pitfalls and len(pitfalls) < 4:
                    pitfalls.append(cleaned_s)
            if (role == "tool" and "-> OK" in s) or PROCESS_STEP_CUE_RE.search(cleaned_s) or PARAM_ADJUST_RE.search(cleaned_s):
                if (
                    cleaned_s not in process_steps
                    and cleaned_s not in decisions
                    and cleaned_s != title
                    and len(process_steps) < 5
                ):
                    process_steps.append(cleaned_s)

        summary_parts: list[str] = []
        for s in sentences[:5]:
            cleaned = _clean_title_prefix(s) or s.lstrip("#-*• ").strip()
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
        # Anchor episode occurred_at to its starting timestamp (earliest substantive record in episode)
        timestamps = sorted(r.timestamp for r in cluster if r.timestamp)
        occurred_at = timestamps[0] if timestamps else f"{day}T00:00:00"

        combined_low = " ".join(sentences).lower()
        kw_hits = sum(1 for kw in HIGH_SIGNAL_KEYWORDS if kw in combined_low)
        source_turns = len(cluster)

        user_only_text = " ".join(s for role, s in tagged_sentences if role == "user")
        if user_only_text and NEGATIVE_CONSTRAINT_RE.search(user_only_text) and len(cluster) <= 3:
            event_kind = "constraint"
        elif user_only_text and PREFERENCE_CUE_RE.search(user_only_text) and len(cluster) <= 3:
            event_kind = "preference"
        elif claims or len(decisions) >= 1:
            event_kind = "decision"
        elif kw_hits >= 1 or source_turns >= 3 or len(related_paths) >= 2 or len(process_steps) >= 1 or len(pitfalls) >= 1:
            event_kind = "task"
        else:
            event_kind = "discussion"

        source_origin = classify_source_origin(cluster)
        has_user_grounding = source_origin == "user_fact"
        base_conf = 0.68 if has_user_grounding else (0.58 if source_origin == "tool_log" else 0.45)
        confidence = round(
            min(
                0.96 if has_user_grounding else (0.82 if source_origin == "tool_log" else 0.68),
                base_conf
                + min(0.16, 0.03 * source_turns)
                + min(0.10, 0.02 * kw_hits),
            ),
            2,
        )
        importance = min(0.98, round(0.45 + 0.08 * kw_hits + 0.04 * min(source_turns, 5), 2))
        if event_kind == "constraint" and has_user_grounding:
            importance = max(importance, 0.92)
            confidence = max(confidence, 0.94)
        elif event_kind == "preference" and has_user_grounding:
            importance = max(importance, 0.90)
            confidence = max(confidence, 0.92)
        if source_origin == "agent_output":
            importance = round(importance * 0.72, 2)

        seed = f"{day}:{index}:{cluster[0].record_id}:{title}"
        event_id = f"evt:{day}:{hashlib.sha1(seed.encode('utf-8')).hexdigest()[:10]}"
        foresight_items = extract_foresight_items(tagged_sentences, day=day)
        compressed_summary = normalize_semantic_text(
            summary_text or title,
            day=day,
            known_paths=related_paths,
            known_entities=entities,
        )[:420]
        compressed_title = normalize_semantic_text(
            title,
            day=day,
            known_paths=related_paths,
            known_entities=entities,
        )[:78]
        memory_layer = classify_memory_layer(
            event_kind,
            pitfalls=pitfalls,
            decisions=decisions,
            process_steps=process_steps,
            fact_claims=claims,
        )
        mem_cube_scope = "user" if event_kind in {"preference", "constraint"} else ("project" if related_paths else "global")

        return MemoryEvent(
            event_id=event_id,
            day=day,
            title=compressed_title or title,
            summary=compressed_summary or title,
            occurred_at=occurred_at,
            importance=importance,
            event_kind=event_kind,
            memory_layer=memory_layer,
            source_origin=source_origin,
            mem_cube_scope=mem_cube_scope,
            source_turns=source_turns,
            confidence=confidence,
            decisions=decisions,
            pitfalls=pitfalls,
            process_steps=process_steps,
            foresight_items=foresight_items,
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
                base.support_count += ev.support_count
                base.importance = max(base.importance, ev.importance)
                base.confidence = round(min(0.98, max(base.confidence, ev.confidence) + 0.03), 2)
                for fi in ev.foresight_items:
                    if fi not in base.foresight_items and len(base.foresight_items) < 4:
                        base.foresight_items.append(fi)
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
                for pf in ev.pitfalls:
                    if pf not in base.pitfalls and len(base.pitfalls) < 6:
                        base.pitfalls.append(pf)
                for ps in ev.process_steps:
                    if ps not in base.process_steps and len(base.process_steps) < 8:
                        base.process_steps.append(ps)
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
        if not records:
            return self._fallback.extract_day(day, records)
        # Pre-apply deterministic Deny-First Write Gate BEFORE spending any LLM tokens!
        clean_records = [
            r
            for r in records
            if len(r.content.strip()) >= self.config.min_record_chars
            and not any(p in r.content for p in SELF_ECHO_PHRASES)
        ]
        admitted_records: list[RawMemoryRecord] = []
        for cluster in HeuristicExtractor._cluster_records(clean_records):
            if HeuristicExtractor._admit_cluster(cluster):
                admitted_records.extend(cluster)
        if not admitted_records:
            return DaySummary(
                day=day,
                overview=f"{day} 仅包含连通性测试或元查询，无实质任务记录。",
                events=[],
                source_files=sorted({r.source_path for r in records}),
                record_count=len(records),
            )
        if not self.llm.is_available():
            return self._fallback.extract_day(day, admitted_records)
        try:
            return self._extract_via_llm(day, admitted_records, total_source_records=len(records))
        except Exception:
            return self._fallback.extract_day(day, admitted_records)

    def _extract_via_llm(
        self,
        day: str,
        records: list[RawMemoryRecord],
        *,
        total_source_records: int | None = None,
    ) -> DaySummary:
        by_id = {r.record_id: r for r in records}
        batches = self._build_llm_batches(records, max_records=36, max_chars=14000)

        system_prompt = (
            "你是 dsh-memgraph 的工作日志与记忆提炼模型（CoALA 双层保留原则）。"
            "你会收到某一天的原始对话记录（每条包含 record_id、role、timestamp、cwd、content），以及此前已记录的近期事项 prior_open_items。\n"
            "请遵守以下原则：\n"
            "1. **禁止过度过滤日常工作**：凡是真实发生的工作与操作（写代码、改 UI、跑测试/基准、安装配置、排查报错、渲染视频、调研方案、文档编写等），"
            "即使只是阶段性操作，也要作为工作日志（task/worklog）保留下来，绝不要以“不够长期”为由丢弃！\n"
            "2. **仅过滤纯噪声、模型自述与自我指涉**：只跳过纯连通性测试（如 hi/test/123）、无实质内容的寒暄、模型自我身份声明（如“我是某某模型，由某某公司开发”）、"
            "反复出现的常驻系统/方法论模板提示词，以及“盘点本机历史记忆”的元查询及其盘点回声。\n"
            "3. **保留负向约束、踩坑教训与试错过程（Anti-Patterns & Process）**：除了正向结论，还要把踩过的坑/报错写入 \"pitfalls\"，把尝试过的路径/临时调整的参数写入 \"process_steps\"，把用户口头纠偏（如“以后别这样”“这个方向不对”“默认用 X”）单独标记为 \"constraint\" 或 \"preference\"。\n"
            "4. **严格物理区分来源主体（source_origin）**：每条事件必须标注 \"source_origin\": \"user_fact\"|\"tool_log\"|\"agent_output\"：\n"
            "   - \"user_fact\"：有明确用户诉求、用户经历或用户确认决定的事件；\n"
            "   - \"tool_log\"：纯工具客观执行观测（报错/构建/测试结果）；\n"
            "   - \"agent_output\"：仅来自助手分析、猜测或总结而未经用户确认的内容（绝不可标成 user_fact！）。\n"
            "   同时在 summary 中明确区分“用户诉求/事实”与“助手分析”。\n"
            "5. **按真实主题切分与同日原地合并**：同一会话包含多个主题时拆成独立事件；若本批记录是当天已有事件（prior_open_items 中同日条目）的延续，"
            "请在该事件上填写 \"merge_into_event_id\": \"evt:...\"，系统会将其原地合并而非重复新建碎片事件。\n"
            "6. **跨会话状态演进（ADD / UPDATE / RESOLVE）**：对照 prior_open_items，若今天修复了旧缺陷、完成了待办或推翻了旧方案，"
            "在 state_updates 中显式记录 {\"action\": \"resolve\"|\"supersede\"|\"update\", \"target_event_id\": str, "
            "\"subject\": str, \"predicate\": str, \"obj\": str, \"note\": str}。\n"
            "7. **严格绑定溯源**：每条事件必须在 record_ids 中列出它所依据的原始 record_id。\n"
            "仅返回 JSON 对象：\n"
            "{\"overview\": str, \"events\": [{\"title\": str, \"summary\": str, \"merge_into_event_id\": str|null, "
            "\"event_kind\": \"task\"|\"decision\"|\"discussion\"|\"preference\"|\"constraint\", "
            "\"source_origin\": \"user_fact\"|\"tool_log\"|\"agent_output\", "
            "\"importance\": float, \"decisions\": [str], \"pitfalls\": [str], \"process_steps\": [str], \"entities\": [str], \"related_paths\": [str], "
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
                if META_MEMORY_QUERY_RE.search(title) or any(p in summary for p in SELF_ECHO_PHRASES):
                    continue
                # Filter out self-referential meta-critique claims about the memory plugin itself
                claims = [
                    c
                    for c in claims
                    if not any(k in c.subject for k in ("记忆图谱", "记忆插件", "全局记忆"))
                ]
                entities = [str(e).strip() for e in item.get("entities", []) if _is_valid_entity_token(str(e))]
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
                source_origin = classify_source_origin(ref_records, item.get("source_origin"))
                raw_conf = float(item.get("confidence", 0.85 if source_origin == "user_fact" else 0.65))
                if source_origin == "agent_output":
                    raw_conf = min(raw_conf, 0.72)
                pitfalls = [str(p) for p in item.get("pitfalls", []) if str(p).strip()][:5]
                process_steps = [str(s) for s in item.get("process_steps", []) if str(s).strip()][:6]
                all_events.append(
                    MemoryEvent(
                        event_id=event_id,
                        day=day,
                        title=title,
                        summary=summary or title,
                        occurred_at=occurred_at,
                        importance=max(0.0, min(1.0, float(item.get("importance", 0.75)))),
                        event_kind=kind,
                        source_origin=source_origin,
                        source_turns=len(ref_records),
                        confidence=round(raw_conf, 2),
                        decisions=decisions,
                        pitfalls=pitfalls,
                        process_steps=process_steps,
                        fact_claims=claims,
                        entities=entities,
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
                else f"{day} 仅包含连通性测试或元查询，无实质任务记录。"
            )
        )
        return DaySummary(
            day=day,
            overview=overview,
            events=events,
            source_files=sorted({r.source_path for r in records}),
            record_count=total_source_records if total_source_records is not None else len(records),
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
