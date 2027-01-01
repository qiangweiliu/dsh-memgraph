"""L3: Strictly read-only RawMemoryPort adapter for local dsh files (including session.v4.jsonl.zstd)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from dsh_memgraph.domain.models import ProvenancePointer, RawMemoryRecord
from dsh_memgraph.domain.ports import RawMemoryPort


SUPPORTED_EXTENSIONS = {".jsonl", ".json", ".md", ".markdown", ".txt", ".log", ".zstd", ".zst"}
DATE_IN_NAME_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})")
ISO_TS_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})[T\s](\d{2}:\d{2}(?::\d{2})?)")
MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")

# Assistant self-echo & refusal phrases that must NEVER be re-ingested into memory (breaks feedback loop)
MEMORY_ECHO_MARKERS = (
    "<dsh-memgraph-memory>",
    "<dsh-memgraph-memory ",
    "dsh-memgraph 全局记忆图谱",
    "根据本机 DSH 会话历史记忆图谱",
    "根据本机记忆图谱",
    "根据本机的记忆图谱",
    "根据本机图谱",
    "根据记忆图谱",
    "记忆图谱记录",
    "已被写门控自动过滤",
    "连通性测试或元查询",
    "没有查到实质性任务记录",
    "memory_recall_audit",
    "memory_graph_stats",
    "[id=evt:",
    "[反确认偏误约束]",
    "参考边界] 以下为本机",
    "### 相关历史摘录",
    "### 用户真实记录",
    "### 过往助手输出",
    "我没有访问你本地PC",
    "我没有访问你本地 PC",
    "无法访问你本地PC",
    "无法访问你本地 PC",
    "我无法访问你本地",
    "当前记忆图谱中未检索到",
    "No substantive task has been started",
    "connectivity/smoke-test",
)

# Read-only inspection / debug tools whose successful raw dumps are noise unless they failed
NOISY_INSPECTION_TOOLS = {
    "grep", "glob", "read_file", "read", "list_dir", "ls", "find", "stat", "cat",
    "fs_read", "fs_list", "fs_search", "fs_glob", "search",
}

SCAFFOLD_HEADING_RE = re.compile(
    r"^\s*#{1,6}\s*(?:Primary Request and Intent|Key Technical Concepts|Key Context|Files and Code Sections|"
    r"Errors and Fixes|Problem Solving|All user messages|Pending Tasks|Current Work|Current Progress|"
    r"Next Steps|Recent Actions|Optional Next Step|Context Checkpoint|System Reminder|Conversation Summary)\s*$",
    re.IGNORECASE,
)


def _strip_scaffold_headings(text: str) -> str:
    kept = [line for line in text.splitlines() if not SCAFFOLD_HEADING_RE.match(line)]
    return "\n".join(kept).strip()


def _is_memory_echo(text: str) -> bool:
    return any(marker in text for marker in MEMORY_ECHO_MARKERS)


def _decompress_zstd(raw_bytes: bytes) -> bytes:
    """Decompress zstd payload via Python 3.14 stdlib, optional `zstandard`, DSH Node v24 bridge, or `zstd` CLI."""
    try:
        from compression import zstd as std_zstd  # type: ignore[import-not-found]

        return std_zstd.decompress(raw_bytes)
    except ImportError:
        pass
    try:
        import zstandard  # type: ignore[import-not-found]

        dctx = zstandard.ZstdDecompressor()
        with dctx.stream_reader(io.BytesIO(raw_bytes)) as reader:
            return reader.read()
    except ImportError:
        pass

    # Fallback 1: Built-in localhost bridge powered by DSH's bundled Node.js v24 native `zlib.zstdDecompressSync`
    bridge_url = os.environ.get("DSH_MEMGRAPH_ZSTD_URL", "").strip()
    if bridge_url:
        headers = {"Content-Type": "application/octet-stream"}
        token = os.environ.get("DSH_MEMGRAPH_ZSTD_TOKEN", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(bridge_url, data=raw_bytes, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read()

    # Fallback 2: System `zstd` CLI if installed
    try:
        proc = subprocess.run(
            ["zstd", "-d", "-c", "-q"],
            input=raw_bytes,
            capture_output=True,
            timeout=30,
            check=True,
        )
        return proc.stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(
            "Reading .zstd DSH sessions requires Python 3.14+ (stdlib compression.zstd), "
            "DSH Node v24 zstd bridge (DSH_MEMGRAPH_ZSTD_URL), or `zstandard`."
        ) from exc


def _extract_text_blocks(blocks: Any, *, include_reasoning: bool = False) -> str:
    if isinstance(blocks, str):
        return blocks.strip()
    if not isinstance(blocks, list):
        return ""
    parts: list[str] = []
    for item in blocks:
        if isinstance(item, str) and item.strip():
            parts.append(item.strip())
        elif isinstance(item, dict):
            btype = str(item.get("type") or "text")
            if btype == "reasoning" and not include_reasoning:
                continue
            text = item.get("text") or item.get("content")
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
    return "\n".join(parts).strip()


class LocalFileMemoryAdapter(RawMemoryPort):
    """Reads dsh local raw memory files (plain or .zstd compressed) without ever mutating them."""

    def __init__(self, raw_memory_dir: str | Path) -> None:
        self.raw_memory_dir = Path(raw_memory_dir).expanduser().resolve()

    def list_sources(self) -> list[Path]:
        if not self.raw_memory_dir.exists():
            return []
        return [
            p
            for p in sorted(self.raw_memory_dir.rglob("*"))
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
        ]

    def read_records(self, source_path: Path) -> list[RawMemoryRecord]:
        path = Path(source_path).resolve()
        suffixes = [s.lower() for s in path.suffixes]
        if suffixes and suffixes[-1] in {".zstd", ".zst"}:
            try:
                text = _decompress_zstd(path.read_bytes()).decode("utf-8", errors="replace")
            except Exception:
                return []
            if len(suffixes) >= 2 and suffixes[-2] == ".jsonl":
                return self._read_jsonl_lines(path, text.splitlines())
            if len(suffixes) >= 2 and suffixes[-2] == ".json":
                return self._read_json_text(path, text)
            return self._read_text_lines(path, text.splitlines())

        suffix = path.suffix.lower()
        if suffix == ".jsonl":
            return self._read_jsonl_lines(path, path.read_text(encoding="utf-8", errors="replace").splitlines())
        if suffix == ".json":
            return self._read_json_text(path, path.read_text(encoding="utf-8", errors="replace"))
        return self._read_text_lines(path, path.read_text(encoding="utf-8", errors="replace").splitlines())

    def fetch_detail(self, pointer: ProvenancePointer, context_lines: int = 3) -> str:
        if pointer.source_path.startswith("git://"):
            commits_str = ", ".join(pointer.record_ids[:10])
            header = f"[Workspace Git Activity: {pointer.source_path[6:]} | commits={commits_str}]"
            return f"{header}\n{pointer.excerpt}" if pointer.excerpt else header
        path = Path(pointer.source_path)
        if not path.exists() or not path.is_file():
            return f"[Source file not found: {pointer.source_path}]"
        if path.suffix.lower() in {".zstd", ".zst"}:
            try:
                text = _decompress_zstd(path.read_bytes()).decode("utf-8", errors="replace")
            except Exception as exc:
                return f"[Failed to decompress {pointer.source_path}: {exc}]"
            lines = text.splitlines()
        else:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        if not lines:
            return ""
        if pointer.start_line is None:
            selected = [(i + 1, line) for i, line in enumerate(lines[:100])]
        else:
            start_idx = max(0, pointer.start_line - 1 - max(0, context_lines))
            end_line = pointer.end_line if pointer.end_line is not None else pointer.start_line
            end_idx = min(len(lines), end_line + max(0, context_lines))
            selected = [(i + 1, lines[i]) for i in range(start_idx, end_idx)]

        # For DSH v4 JSONL/JSONL.ZSTD sessions, format semantic dialogue & tool frames cleanly
        # instead of dumping raw streaming JSON metadata/signatures.
        suffixes = [s.lower() for s in path.suffixes]
        is_jsonl = ".jsonl" in suffixes
        if is_jsonl:
            formatted = self._format_dsh_detail_lines(selected, fallback_day=self._infer_default_day(path))
            if formatted:
                return "\n".join(formatted)
        return "\n".join(f"{ln}: {txt[:800]}" for ln, txt in selected)

    def _format_dsh_detail_lines(self, selected: list[tuple[int, str]], *, fallback_day: str) -> list[str]:
        out: list[str] = []
        saw_v4_frame = False
        for line_no, raw in selected:
            stripped = raw.strip()
            if not stripped or not stripped.startswith("{"):
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict) or not isinstance(obj.get("type"), str):
                continue
            ev_type = obj["type"]
            if "/" not in ev_type and ev_type != "session":
                continue
            saw_v4_frame = True
            _, ts = self._extract_day_and_ts(obj.get("time"), fallback_day)
            if ev_type == "user/message":
                data = obj.get("data") or {}
                src_kind = (data.get("source") or {}).get("kind")
                if src_kind and src_kind != "user":
                    continue
                content = _extract_text_blocks(data.get("content"))
                if content and not content.startswith("<system-reminder>") and not content.startswith("Current runtime context."):
                    out.append(f"[L{line_no} | {ts} | USER] {self._truncate_clean(content, 800)}")
            elif ev_type == "assistant/message":
                data = obj.get("data") or {}
                msg = data.get("message") or {}
                content = _extract_text_blocks(msg.get("content"), include_reasoning=False)
                if content and not _is_memory_echo(content):
                    out.append(f"[L{line_no} | {ts} | ASSISTANT] {self._truncate_clean(content, 800)}")
            elif ev_type == "tool/result":
                data = obj.get("data") or {}
                tname = str(data.get("name") or data.get("toolName") or "").strip()
                if tname and not tname.startswith("memory_"):
                    is_err = bool(data.get("isError") or data.get("error"))
                    raw_out = _extract_text_blocks(data.get("content") or data.get("result") or data.get("output"))
                    if not raw_out and isinstance(data.get("error"), str):
                        raw_out = data["error"]
                    snippet = self._truncate_clean(raw_out, 240)
                    if snippet or is_err:
                        out.append(f"[L{line_no} | {ts} | TOOL {tname} -> {'ERROR' if is_err else 'OK'}] {snippet}")
            elif ev_type == "compaction/summary":
                data = obj.get("data") or {}
                content = _strip_scaffold_headings(_extract_text_blocks(data.get("summary")))
                if content and not _is_memory_echo(content):
                    out.append(f"[L{line_no} | {ts} | SUMMARY] {self._truncate_clean(content, 600)}")
        if saw_v4_frame and not out:
            return ["[该行区间仅包含流式元数据/系统帧，无实质对话内容]"]
        return out

    @staticmethod
    def _truncate_clean(text: str, limit: int) -> str:
        compact = re.sub(r"\s+", " ", text or "").strip()
        if len(compact) <= limit:
            return compact
        cut = compact[:limit]
        for sep in ("。", "；", "\n", ". ", "，", ",", " "):
            idx = cut.rfind(sep)
            if idx >= limit // 2:
                cut = cut[: idx + (1 if sep in {"。", "；", "，"} else 0)]
                break
        return cut.rstrip(" ,;:") + "..."

    def _infer_default_day(self, path: Path) -> str:
        m = DATE_IN_NAME_RE.search(path.name)
        if m:
            return m.group(1)
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")

    @staticmethod
    def _extract_day_and_ts(raw_ts: Any, fallback_day: str) -> tuple[str, str]:
        if isinstance(raw_ts, (int, float)) and raw_ts > 0:
            # Handle both Unix seconds and Unix milliseconds (DSH session.v4 uses ms)
            epoch_s = raw_ts / 1000.0 if raw_ts > 1e11 else float(raw_ts)
            try:
                dt = datetime.fromtimestamp(epoch_s)
                return dt.strftime("%Y-%m-%d"), dt.isoformat(timespec="seconds")
            except (OSError, OverflowError, ValueError):
                pass
        if isinstance(raw_ts, str) and raw_ts.strip():
            text = raw_ts.strip()
            m = DATE_IN_NAME_RE.search(text)
            if m:
                return m.group(1), text
        return fallback_day, f"{fallback_day}T00:00:00"

    @staticmethod
    def _make_record_id(source_path: Path, line_no: int, content: str) -> str:
        digest = hashlib.sha1(f"{source_path}:{line_no}:{content[:80]}".encode("utf-8")).hexdigest()[:12]
        return f"rec:{digest}"

    def _read_jsonl_lines(self, path: Path, lines: list[str]) -> list[RawMemoryRecord]:
        fallback_day = self._infer_default_day(path)
        records: list[RawMemoryRecord] = []
        session_id: str | None = None
        session_cwd: str | None = None

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError:
                records.append(
                    RawMemoryRecord(
                        record_id=self._make_record_id(path, idx, stripped),
                        timestamp=f"{fallback_day}T00:00:00",
                        day=fallback_day,
                        content=stripped,
                        source_path=str(path),
                        start_line=idx,
                        end_line=idx,
                    )
                )
                continue
            if not isinstance(obj, dict):
                continue

            # Native DeepSeek Harness session.v4.jsonl format
            ev_type = obj.get("type")
            if isinstance(ev_type, str):
                if ev_type == "session":
                    session_id = str(obj.get("id") or session_id or "") or None
                    session_cwd = str(obj.get("cwd") or session_cwd or "") or None
                    if obj.get("createdAt"):
                        fallback_day, _ = self._extract_day_and_ts(obj.get("createdAt"), fallback_day)
                    continue

                if ev_type == "user/message":
                    data = obj.get("data") or {}
                    src_kind = (data.get("source") or {}).get("kind")
                    if src_kind and src_kind != "user":
                        continue
                    content = _extract_text_blocks(data.get("content"))
                    if content and not content.startswith("<system-reminder>") and not content.startswith("Current runtime context."):
                        day, ts = self._extract_day_and_ts(obj.get("time"), fallback_day)
                        records.append(
                            RawMemoryRecord(
                                record_id=self._make_record_id(path, idx, content),
                                timestamp=ts,
                                day=day,
                                content=content[:4000],
                                source_path=str(path),
                                start_line=idx,
                                end_line=idx,
                                session_id=session_id,
                                role="user",
                                cwd=session_cwd,
                                tags=("dsh-session", "user"),
                            )
                        )
                    continue

                if ev_type == "assistant/message":
                    data = obj.get("data") or {}
                    msg = data.get("message") or {}
                    content = _extract_text_blocks(msg.get("content"), include_reasoning=False)
                    if content and not _is_memory_echo(content):
                        day, ts = self._extract_day_and_ts(obj.get("time"), fallback_day)
                        records.append(
                            RawMemoryRecord(
                                record_id=self._make_record_id(path, idx, content),
                                timestamp=ts,
                                day=day,
                                content=content[:4000],
                                source_path=str(path),
                                start_line=idx,
                                end_line=idx,
                                session_id=session_id,
                                role="assistant",
                                cwd=session_cwd,
                                tags=("dsh-session", "assistant"),
                            )
                        )
                    continue

                if ev_type == "compaction/summary":
                    data = obj.get("data") or {}
                    content = _strip_scaffold_headings(_extract_text_blocks(data.get("summary")))
                    if content and not _is_memory_echo(content):
                        day, ts = self._extract_day_and_ts(obj.get("time"), fallback_day)
                        records.append(
                            RawMemoryRecord(
                                record_id=self._make_record_id(path, idx, content),
                                timestamp=ts,
                                day=day,
                                content=content[:4000],
                                source_path=str(path),
                                start_line=idx,
                                end_line=idx,
                                session_id=session_id,
                                role="summary",
                                cwd=session_cwd,
                                tags=("dsh-session", "compaction"),
                            )
                        )
                    continue

                if ev_type == "tool/result":
                    # Capture compact objective execution evidence while skipping noisy read-only debug dumps
                    data = obj.get("data") or {}
                    tool_name = str(data.get("name") or data.get("toolName") or "").strip()
                    if tool_name and not tool_name.startswith("memory_"):
                        is_err = bool(data.get("isError") or data.get("error"))
                        if not is_err and tool_name.lower() in NOISY_INSPECTION_TOOLS:
                            continue
                        raw_out = _extract_text_blocks(data.get("content") or data.get("result") or data.get("output"))
                        if not raw_out and isinstance(data.get("error"), str):
                            raw_out = data["error"]
                        snippet = re.sub(r"\s+", " ", raw_out).strip()[:260]
                        if (snippet and not _is_memory_echo(snippet)) or is_err:
                            status_lbl = "ERROR" if is_err else "OK"
                            obs_text = f"[Tool Observation: {tool_name} -> {status_lbl}] {snippet}".strip()
                            day, ts = self._extract_day_and_ts(obj.get("time"), fallback_day)
                            records.append(
                                RawMemoryRecord(
                                    record_id=self._make_record_id(path, idx, obs_text),
                                    timestamp=ts,
                                    day=day,
                                    content=obs_text,
                                    source_path=str(path),
                                    start_line=idx,
                                    end_line=idx,
                                    session_id=session_id,
                                    role="tool",
                                    cwd=session_cwd,
                                    tags=("dsh-session", "tool", "error" if is_err else "ok"),
                                )
                            )
                    continue

                # Ignore non-semantic DSH v4 telemetry frames (step/start, llm/retry, etc.)
                if "/" in ev_type or ev_type in {"session"}:
                    continue

            # Generic JSONL memory record format
            content = str(obj.get("content") or obj.get("text") or obj.get("message") or "").strip()
            if not content:
                continue
            day, ts = self._extract_day_and_ts(
                obj.get("timestamp") or obj.get("ts") or obj.get("time") or obj.get("date"),
                fallback_day,
            )
            tags = obj.get("tags") or []
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]
            records.append(
                RawMemoryRecord(
                    record_id=str(obj.get("id") or obj.get("record_id") or self._make_record_id(path, idx, content)),
                    timestamp=ts,
                    day=day,
                    content=content,
                    source_path=str(path),
                    start_line=idx,
                    end_line=idx,
                    session_id=obj.get("session_id") or obj.get("session") or session_id,
                    role=str(obj.get("role") or "user"),
                    cwd=obj.get("cwd") or obj.get("path") or obj.get("project_path") or session_cwd,
                    tags=tuple(str(t) for t in tags),
                )
            )
        return records

    def _read_json_text(self, path: Path, text: str) -> list[RawMemoryRecord]:
        fallback_day = self._infer_default_day(path)
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return []
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict):
            items = payload.get("records") or payload.get("messages") or payload.get("memories") or [payload]
        else:
            return []

        records: list[RawMemoryRecord] = []
        for idx, obj in enumerate(items, start=1):
            if not isinstance(obj, dict):
                continue
            content = str(obj.get("content") or obj.get("text") or obj.get("message") or "").strip()
            if not content:
                continue
            day, ts = self._extract_day_and_ts(
                obj.get("timestamp") or obj.get("ts") or obj.get("time") or obj.get("date"),
                fallback_day,
            )
            records.append(
                RawMemoryRecord(
                    record_id=str(obj.get("id") or obj.get("record_id") or self._make_record_id(path, idx, content)),
                    timestamp=ts,
                    day=day,
                    content=content,
                    source_path=str(path),
                    start_line=idx,
                    end_line=idx,
                    session_id=obj.get("session_id") or obj.get("session"),
                    role=str(obj.get("role") or "user"),
                    cwd=obj.get("cwd") or obj.get("path"),
                    tags=tuple(str(t) for t in (obj.get("tags") or [])),
                )
            )
        return records

    def _read_text_lines(self, path: Path, lines: list[str]) -> list[RawMemoryRecord]:
        fallback_day = self._infer_default_day(path)
        records: list[RawMemoryRecord] = []

        current_day = fallback_day
        current_session: str | None = None
        block_lines: list[str] = []
        block_start = 1

        def flush(end_line: int) -> None:
            nonlocal block_lines
            content = "\n".join(block_lines).strip()
            if not content:
                block_lines = []
                return
            ts_match = ISO_TS_RE.search(content)
            day = ts_match.group(1) if ts_match else current_day
            ts = f"{ts_match.group(1)}T{ts_match.group(2)}" if ts_match else f"{day}T00:00:00"
            records.append(
                RawMemoryRecord(
                    record_id=self._make_record_id(path, block_start, content),
                    timestamp=ts,
                    day=day,
                    content=content,
                    source_path=str(path),
                    start_line=block_start,
                    end_line=end_line,
                    session_id=current_session,
                )
            )
            block_lines = []

        for line_no, raw_line in enumerate(lines, start=1):
            stripped = raw_line.strip()
            heading = MD_HEADING_RE.match(stripped)
            if heading:
                flush(line_no - 1)
                heading_text = heading.group(2).strip()
                date_match = DATE_IN_NAME_RE.search(heading_text)
                if date_match:
                    current_day = date_match.group(1)
                    if heading_text == date_match.group(1):
                        block_start = line_no + 1
                        continue
                else:
                    current_session = heading_text
                block_start = line_no
                block_lines = [raw_line]
                continue

            if not stripped:
                flush(line_no - 1)
                block_start = line_no + 1
                continue

            if not block_lines:
                block_start = line_no
            block_lines.append(raw_line)

        flush(len(lines))
        return records
