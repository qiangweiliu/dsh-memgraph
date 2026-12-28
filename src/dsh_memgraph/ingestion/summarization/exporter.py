"""L1A: Exports human-readable daily Markdown digests with provenance coordinates."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from dsh_memgraph.domain.models import DaySummary


def export_day_markdown(export_dir: Path, summary: DaySummary) -> Path:
    export_dir.mkdir(parents=True, exist_ok=True)
    target = export_dir / f"{summary.day}.md"
    status_label = "已归档 (FINALIZED)" if summary.is_finalized else "当日增量更新中 (ACTIVE)"

    lines = [
        f"# {summary.day} 记忆摘要（插件衍生记忆）",
        "",
        f"> 状态：{status_label} | 原始记录数：{summary.record_count}",
        "",
        f"**总览**：{summary.overview}",
        "",
        "## 重要事件与原文溯源索引",
        "",
    ]
    for idx, ev in enumerate(summary.events, start=1):
        lines.append(f"### {idx}. {ev.title}（重要度：{ev.importance:.2f}）")
        lines.append(f"- **事件 ID**：`{ev.event_id}`")
        lines.append(f"- **发生时间**：`{ev.occurred_at}`")
        lines.append(f"- **摘要**：{ev.summary}")
        if ev.decisions:
            lines.append(f"- **关键决策**：{'；'.join(ev.decisions)}")
        if ev.fact_claims:
            claims_str = "；".join(f"({c.subject} -[{c.predicate}]-> {c.obj})" for c in ev.fact_claims)
            lines.append(f"- **事实声明**：{claims_str}")
        if ev.related_paths:
            lines.append(f"- **关联路径**：{', '.join(f'`{p}`' for p in ev.related_paths)}")
        if ev.entities:
            lines.append(f"- **涉及实体**：{', '.join(ev.entities)}")
        lines.append("- **详细记忆查寻位置（Provenance）**：")
        for p in ev.provenance:
            loc = f"`{p.source_path}`"
            if p.start_line is not None:
                loc += f" (L{p.start_line}-L{p.end_line or p.start_line})"
            if p.session_id:
                loc += f" [session: `{p.session_id}`]"
            if p.time_start:
                loc += f" [{p.time_start} ~ {p.time_end or p.time_start}]"
            lines.append(f"  - {loc}")
        lines.append("")

    content = "\n".join(lines)
    # Atomic write via same-directory temp file + os.replace to prevent concurrent write corruption
    fd, tmp_name = tempfile.mkstemp(prefix=f".{summary.day}.", suffix=".tmp", dir=str(export_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_f:
            tmp_f.write(content)
            tmp_f.flush()
            os.fsync(tmp_f.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target
