"""L5A: Unified DshMemGraphPlugin facade exposing write, read, and consolidation channels."""

from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dsh_memgraph.domain.cancellation import CancellationToken
from dsh_memgraph.domain.config import MemGraphConfig
from dsh_memgraph.app.container import AppContainer, build_container
from dsh_memgraph.app.telemetry import (
    CONSOLIDATE_STAGE_DEFS,
    QUERY_STAGE_DEFS,
    SYNC_STAGE_DEFS,
)
from dsh_memgraph.domain.events import ConsolidationReport, PipelineKind, StageState, SummarizationDelta
from dsh_memgraph.domain.exceptions import IsolationError, OperationCancelledError
from dsh_memgraph.domain.models import (
    CommunitySummary,
    DayStatus,
    DaySummary,
    EdgeType,
    MemoryEvent,
    ProvenancePointer,
    QueryContext,
    QueryResult,
    QueryStrategy,
    RelationScope,
    TemporalGraphEdge,
)
from dsh_memgraph.domain.ports import (
    DayExtractorPort,
    DirectoryStorePort,
    EmbeddingPort,
    FSWatcherPort,
    GraphStorePort,
    LLMPort,
    RawMemoryPort,
    SearchIndexPort,
    SummaryStorePort,
    llm_usage_session,
)


class DshMemGraphPlugin:
    """Thin public facade over the Hexagonal + CQRS AppContainer for SDK, CLI, MCP, and Daemon."""

    def __init__(
        self,
        config: MemGraphConfig,
        *,
        config_path: str | Path | None = None,
        default_data_dir: str | Path | None = None,
        container: AppContainer | None = None,
        raw_memory: RawMemoryPort | None = None,
        summary_store: SummaryStorePort | None = None,
        directory_store: DirectoryStorePort | None = None,
        graph_store: GraphStorePort | None = None,
        search_index: SearchIndexPort | None = None,
        llm: LLMPort | None = None,
        embedding: EmbeddingPort | None = None,
        watcher: FSWatcherPort | None = None,
        extractor: DayExtractorPort | None = None,
    ) -> None:
        self._custom_ports = {
            "raw_memory": raw_memory,
            "summary_store": summary_store,
            "directory_store": directory_store,
            "graph_store": graph_store,
            "search_index": search_index,
            "llm": llm,
            "embedding": embedding,
            "watcher": watcher,
            "extractor": extractor,
        }
        self._watching = False
        self.config_path: Path | None = Path(config_path).expanduser().resolve() if config_path else None
        env_default = os.environ.get("DSH_MEMGRAPH_DEFAULT_DATA_DIR")
        if default_data_dir is not None:
            self.default_data_dir: Path = Path(default_data_dir).expanduser().resolve()
        elif env_default:
            self.default_data_dir = Path(env_default).expanduser().resolve()
        else:
            # Default to <plugin_repo_root>/data so uninstalling the plugin removes all plugin data
            self.default_data_dir = (Path(__file__).resolve().parents[3] / "data").resolve()
        self.container = container or build_container(
            config,
            raw_memory=raw_memory,
            summary_store=summary_store,
            directory_store=directory_store,
            graph_store=graph_store,
            search_index=search_index,
            llm=llm,
            embedding=embedding,
            watcher=watcher,
            extractor=extractor,
        )
        self.config = self.container.config

    def get_settings(self) -> dict[str, Any]:
        return {
            "plugin_data_dir": str(self.config.plugin_data_path),
            "default_data_dir": str(self.default_data_dir),
            "is_default_dir": self.config.plugin_data_path == self.default_data_dir,
            "config_path": str(self.config_path) if self.config_path else None,
            "raw_memory_dir": str(self.config.raw_memory_path),
            "db_path": str(self.config.db_path),
            "daily_export_path": str(self.config.daily_export_path),
            "llm_enabled": self.container.llm.is_available(),
        }

    def update_data_dir(
        self,
        new_data_dir: str | None,
        *,
        migrate_existing: bool = True,
    ) -> dict[str, Any]:
        """Switch plugin output/data directory at runtime, persist to config, and optionally migrate data."""
        raw_target = (new_data_dir or "").strip()
        target_path = Path(raw_target).expanduser().resolve() if raw_target else self.default_data_dir

        new_cfg = MemGraphConfig.from_dict(self.config.to_dict())
        new_cfg.plugin_data_dir = str(target_path)
        new_cfg.validate_isolation()

        old_dir = self.config.plugin_data_path
        old_db = self.config.db_path
        old_daily = self.config.daily_export_path
        migrated = False

        with self.container.write_lock:
            was_watching = self._watching
            if target_path != old_dir:
                target_path.mkdir(parents=True, exist_ok=True)
                self.container.close()
                if migrate_existing and old_dir.exists():
                    if old_db.exists():
                        for suffix in ("", "-wal", "-shm"):
                            src_file = Path(f"{old_db}{suffix}")
                            if src_file.exists():
                                shutil.copy2(src_file, target_path / src_file.name)
                        migrated = True
                    if old_daily.exists() and old_daily.is_dir():
                        shutil.copytree(old_daily, target_path / "daily_summaries", dirs_exist_ok=True)
                        migrated = True
                    old_usage = old_dir / "token_usage.json"
                    if old_usage.exists():
                        shutil.copy2(old_usage, target_path / "token_usage.json")
                        migrated = True
                self.container = build_container(new_cfg, **self._custom_ports)
                self.config = self.container.config
                if was_watching:
                    self.container.directory.start_watching()
                    self._watching = True

            if self.config_path is not None:
                self.config.save(self.config_path)

        res = self.get_settings()
        res["migrated"] = migrated
        res["previous_data_dir"] = str(old_dir)
        return res

    def get_token_usage(self) -> dict[str, Any]:
        return self.container.token_usage.snapshot()

    def record_token_usage(
        self,
        *,
        layer: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
        total_tokens: int = 0,
        model: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        return self.container.token_usage.record(
            layer=layer,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
            total_tokens=total_tokens,
            model=model,
            session_id=session_id,
        )

    def reset_token_usage(self) -> dict[str, Any]:
        return self.container.token_usage.reset()

    def list_projects(self) -> list[dict[str, Any]]:
        """Project-centric longitudinal view: each detected workspace project + its summary + cross-day events."""
        from dsh_memgraph.domain.models import NodeType

        proj_nodes = self.container.graph_store.list_nodes(node_type=NodeType.PROJECT)
        all_events = self.container.summary_store.list_events()
        results: list[dict[str, Any]] = []
        for p in proj_nodes:
            p_path = str(p.properties.get("path") or "")
            p_path_norm = p_path.lower().replace("/", "\\")
            matched_events: list[dict[str, Any]] = []
            for ev in all_events:
                if p_path_norm and any(
                    str(rp).lower().replace("/", "\\").startswith(p_path_norm)
                    for rp in ev.related_paths
                ):
                    matched_events.append(
                        {
                            "event_id": ev.event_id,
                            "day": ev.day,
                            "event_kind": ev.event_kind,
                            "title": ev.title,
                            "summary": ev.summary[:200],
                        }
                    )
            results.append(
                {
                    "project_id": p.node_id,
                    "name": p.label,
                    "path": p_path,
                    "summary": str(p.properties.get("summary") or ""),
                    "markers": list(p.properties.get("markers") or []),
                    "sample_files": list(p.properties.get("sample_files") or [])[:12],
                    "file_briefs": dict(p.properties.get("file_briefs") or {}),
                    "file_ranks": dict(p.properties.get("file_ranks") or {}),
                    "scoped_rules": list(p.properties.get("scoped_rules") or [])[:6],
                    "event_count": len(matched_events),
                    "recent_events": matched_events[:8],
                }
            )
        results.sort(key=lambda x: (-int(x["event_count"]), str(x["name"]).lower()))
        return results

    def ensure_directory_freshness(
        self,
        *,
        ttl_seconds: float = 5.0,
        force: bool = False,
    ) -> dict[str, Any]:
        """Detect out-of-band external directory modifications and incrementally rescan drifted roots."""
        drift = self.container.directory.detect_external_drift(ttl_seconds=ttl_seconds, force=force)
        if not drift.get("drift_detected"):
            drift["rescanned"] = False
            return drift

        with self.container.write_lock:
            # Re-verify inside lock so concurrent readers never rescan twice
            recheck = self.container.directory.detect_external_drift(ttl_seconds=0.0, force=True)
            if not recheck.get("drift_detected"):
                recheck["rescanned"] = False
                return recheck
            rescan_report = self.container.directory.rescan_roots(recheck["drifted_roots"])
            recheck["rescanned"] = True
            recheck["rescan_report"] = rescan_report
            return recheck

    @staticmethod
    def _tokenize_locate_query(text: str) -> list[str]:
        raw = (text or "").strip().lower()
        if not raw:
            return []
        tokens: list[str] = []
        for tok in re.findall(r"[a-z0-9_.\-]+|[\u4e00-\u9fff]+", raw):
            if len(tok) >= 2:
                tokens.append(tok)
            if re.fullmatch(r"[\u4e00-\u9fff]{3,}", tok):
                for i in range(len(tok) - 1):
                    tokens.append(tok[i : i + 2])
        # Deduplicate preserving order
        seen: set[str] = set()
        out: list[str] = []
        for t in tokens:
            if t not in seen:
                seen.add(t)
                out.append(t)
        return out[:24]

    def locate_directories(
        self,
        query: str,
        *,
        project: str | None = None,
        top_k: int = 8,
        check_drift: bool = True,
        force_check: bool = False,
    ) -> dict[str, Any]:
        """Cross-workspace semantic directory locator with automatic out-of-band drift freshness check."""
        drift = (
            self.ensure_directory_freshness(ttl_seconds=0.0 if force_check else 5.0, force=force_check)
            if check_drift
            else {"checked": False, "drift_detected": False, "rescanned": False}
        )
        dirs = self.container.directory_store.list_directories(only_existing=True)
        if project:
            proj_low = project.strip().lower()
            filtered = [
                d
                for d in dirs
                if proj_low in d.name.lower()
                or proj_low in (d.project_root or "").lower()
                or proj_low in d.path.lower()
            ]
            if filtered:
                dirs = filtered

        q_clean = (query or "").strip()
        q_low = q_clean.lower()
        tokens = self._tokenize_locate_query(q_clean)
        dir_by_id = {d.dir_id: d for d in dirs}

        # Signal 1: FTS5 + Vector index boost on PROJECT & DIRECTORY graph nodes
        search_scores: dict[str, float] = {}
        if q_clean:
            try:
                for hit in self.container.search_index.search_fts(q_clean, limit=25):
                    nid = hit.node_id
                    if nid.startswith("proj:"):
                        nid = "dir:" + nid.split(":", 1)[-1]
                    if nid in dir_by_id:
                        search_scores[nid] = search_scores.get(nid, 0.0) + 2.5
            except Exception:
                pass
            try:
                if self.container.embedding is not None and self.container.embedding.is_available():
                    q_vec = self.container.embedding.embed_texts([q_clean])[0]
                    for hit in self.container.search_index.search_vectors(q_vec, limit=20):
                        if hit.score < 0.22:
                            continue
                        nid = hit.node_id
                        if nid.startswith("proj:"):
                            nid = "dir:" + nid.split(":", 1)[-1]
                        if nid in dir_by_id:
                            search_scores[nid] = search_scores.get(nid, 0.0) + float(hit.score) * 2.0
            except Exception:
                pass

        # Signal 2: Historical L2 MemoryEvent linkage boost (find which directory hosted a remembered task)
        event_hits_by_dir: dict[str, list[dict[str, str]]] = {}
        if tokens:
            all_events = self.container.summary_store.list_events()
            for ev in all_events:
                ev_hay = f"{ev.title} {ev.summary} {' '.join(ev.entities)} {' '.join(ev.decisions)}".lower()
                matched_ev_toks = [t for t in tokens if t in ev_hay]
                if not matched_ev_toks:
                    continue
                for rp in ev.related_paths:
                    rp_norm = str(rp).replace("\\", "/").rstrip("/").lower()
                    if not rp_norm:
                        continue
                    best_d = None
                    best_len = -1
                    for d in dirs:
                        d_norm = d.path.replace("\\", "/").rstrip("/").lower()
                        if rp_norm == d_norm or rp_norm.startswith(d_norm + "/"):
                            if len(d_norm) > best_len:
                                best_d = d
                                best_len = len(d_norm)
                    if best_d is not None:
                        lst = event_hits_by_dir.setdefault(best_d.dir_id, [])
                        if len(lst) < 3 and not any(x["event_id"] == ev.event_id for x in lst):
                            lst.append({"event_id": ev.event_id, "day": ev.day, "title": ev.title})

        # Combine signals per directory
        scored: list[tuple[float, dict[str, Any]]] = []
        for d in dirs:
            score = search_scores.get(d.dir_id, 0.0)
            reasons: list[str] = []
            if d.dir_id in search_scores:
                reasons.append("索引语义命中")

            name_low = d.name.lower()
            path_low = d.path.replace("\\", "/").lower()
            summary_low = (d.project_summary or "").lower()
            briefs_text_low = " ".join(f"{k} {v}" for k, v in (d.file_briefs or {}).items()).lower()
            role_low = (d.role_tag or "").lower()
            files_low = [(f, f.lower()) for f in d.sample_files]

            if q_low:
                if q_low == name_low:
                    score += 8.0
                    reasons.append(f"目录名精确匹配: {d.name}")
                elif q_low in name_low:
                    score += 4.5
                    reasons.append(f"目录名包含: {d.name}")
                elif q_low in path_low:
                    score += 3.0
                    reasons.append("路径匹配")

                matched_files = [orig for orig, fl in files_low if q_low in fl]
                if matched_files:
                    score += 5.5
                    reasons.append(f"命中代表文件: {', '.join(matched_files[:3])}")

                if q_low in summary_low:
                    score += 3.5
                    reasons.append("README/摘要匹配")
                elif q_low in briefs_text_low:
                    score += 3.5
                    reasons.append("文件头摘要匹配")

                if q_low in role_low and role_low:
                    score += 2.0
                    reasons.append(f"目录角色匹配: {d.role_tag}")

                tok_name_hits = sum(1 for t in tokens if t in name_low)
                tok_file_hits = [orig for orig, fl in files_low if any(t in fl for t in tokens)]
                tok_sum_hits = sum(1 for t in tokens if t in summary_low or t in briefs_text_low)
                if tok_name_hits:
                    score += min(4.0, tok_name_hits * 1.6)
                    if not any("目录名" in r for r in reasons):
                        reasons.append(f"目录名分词命中 ({tok_name_hits})")
                if tok_file_hits:
                    score += min(4.5, len(tok_file_hits) * 1.4)
                    if not any("代表文件" in r for r in reasons):
                        reasons.append(f"文件分词命中: {', '.join(tok_file_hits[:3])}")
                if tok_sum_hits:
                    score += min(3.2, tok_sum_hits * 0.9)
                    if not any("摘要" in r for r in reasons):
                        reasons.append("摘要分词命中")
            else:
                # Empty query -> return key projects and root directories cleanly
                score = (3.0 if d.is_project else 1.0) + max(0.0, 1.0 - d.depth * 0.2) + min(1.5, len(d.sample_files) * 0.1)
                reasons.append("项目根目录" if d.is_project else "工作区目录")

            rel_evs = event_hits_by_dir.get(d.dir_id, [])
            if rel_evs:
                score += min(4.5, len(rel_evs) * 2.2)
                reasons.append(f"关联历史事件: {rel_evs[0]['title']}")

            if q_low and score <= 0.0:
                continue

            # Small tie-breaker favoring projects & shallower hubs
            score += (0.35 if d.is_project else 0.0) + max(0.0, 0.25 - d.depth * 0.04)
            scored.append(
                (
                    score,
                    {
                        "dir_id": d.dir_id,
                        "name": d.name,
                        "path": d.path,
                        "is_project": d.is_project,
                        "project_root": d.project_root,
                        "role_tag": d.role_tag or ("project-root" if d.is_project else "directory"),
                        "summary": d.project_summary,
                        "sample_files": list(d.sample_files[:10]),
                        "file_briefs": dict(d.file_briefs or {}),
                        "file_ranks": dict(d.file_ranks or {}),
                        "scoped_rules": list(d.scoped_rules or [])[:6],
                        "matched_reasons": reasons[:4],
                        "related_events": rel_evs,
                        "dir_mtime_ns": d.dir_mtime_ns,
                        "updated_at": d.updated_at,
                        "score": round(score, 3),
                    },
                )
            )

        scored.sort(key=lambda x: (-x[0], x[1]["path"].lower()))
        lim = max(1, min(int(top_k or 8), 25))
        return {
            "query": q_clean,
            "total_tracked_dirs": len(dirs),
            "matches": [item for _, item in scored[:lim]],
            "drift": drift,
        }

    def build_directory_tree(
        self,
        *,
        target: str | None = None,
        max_depth: int = 3,
        max_dirs: int = 60,
        include_files: bool = True,
        check_drift: bool = True,
        force_check: bool = False,
    ) -> dict[str, Any]:
        """Render a compact token-budgeted indented directory map (Tree-as-a-Map) with drift freshness check."""
        drift = (
            self.ensure_directory_freshness(ttl_seconds=0.0 if force_check else 5.0, force=force_check)
            if check_drift
            else {"checked": False, "drift_detected": False, "rescanned": False}
        )
        all_dirs = self.container.directory_store.list_directories(only_existing=True)
        if not all_dirs:
            return {
                "target": target,
                "max_depth": max_depth,
                "shown_dirs": 0,
                "total_dirs": 0,
                "truncated": False,
                "tree_text": "(当前尚无已监听的工作区目录)",
                "drift": drift,
            }

        # Resolve optional target (project name, directory name, or path)
        roots: list[Any] = []
        if target and target.strip():
            resolved = self.container.directory.resolve_path(target.strip())
            if resolved is not None:
                roots = [resolved]
            else:
                t_low = target.strip().lower()
                roots = [d for d in all_dirs if d.name.lower() == t_low or t_low in d.path.lower()][:2]
        else:
            roots = [d for d in all_dirs if d.parent_path is None]
            if not roots:
                min_d = min(d.depth for d in all_dirs)
                roots = [d for d in all_dirs if d.depth == min_d]

        if not roots:
            return {
                "target": target,
                "max_depth": max_depth,
                "shown_dirs": 0,
                "total_dirs": len(all_dirs),
                "truncated": False,
                "tree_text": f"(未在已监听工作区中找到匹配目录: {target})",
                "drift": drift,
            }

        children_by_parent: dict[str, list[Any]] = {}
        for d in all_dirs:
            if d.parent_path:
                children_by_parent.setdefault(d.parent_path, []).append(d)
        for ch_list in children_by_parent.values():
            ch_list.sort(key=lambda x: (-int(x.is_project), x.name.lower()))

        depth_cap = max(0, min(int(max_depth), 8))
        dir_cap = max(5, min(int(max_dirs), 200))
        lines: list[str] = []
        shown = 0
        truncated = False

        def _render(node: Any, rel_depth: int) -> None:
            nonlocal shown, truncated
            if shown >= dir_cap:
                truncated = True
                return
            shown += 1
            indent = "  " * rel_depth
            role = node.role_tag or ("project-root" if node.is_project else "directory")
            badge = f"[project:{','.join(node.project_markers[:2])}]" if node.is_project else (f"[{role}]" if role and role != "directory" else "")
            header = f"{indent}- {node.name}/" + (f" {badge}" if badge else "")
            if rel_depth == 0:
                header += f"  ({node.path})"
            if include_files and node.sample_files:
                preview = ", ".join(node.sample_files[:6])
                more = f" +{len(node.sample_files) - 6}" if len(node.sample_files) > 6 else ""
                header += f"  | files: {preview}{more}"
            lines.append(header)
            if node.is_project and node.project_summary:
                lines.append(f"{indent}  # {node.project_summary[:140]}")

            kids = children_by_parent.get(node.path, [])
            if kids and rel_depth >= depth_cap:
                lines.append(f"{indent}  ... ({len(kids)} 个子目录已折叠，可增大 max_depth 查看)")
                truncated = True
                return
            for child in kids:
                if shown >= dir_cap:
                    truncated = True
                    lines.append(f"{indent}  ... (已达显示上限 max_dirs={dir_cap})")
                    return
                _render(child, rel_depth + 1)

        def _count_subtree(node: Any) -> int:
            return 1 + sum(_count_subtree(ch) for ch in children_by_parent.get(node.path, []))

        subtree_total = sum(_count_subtree(r) for r in roots)
        for r in roots:
            _render(r, 0)

        return {
            "target": target,
            "roots": [r.path for r in roots],
            "max_depth": depth_cap,
            "shown_dirs": shown,
            "total_dirs": subtree_total,
            "total_tracked_dirs": len(all_dirs),
            "truncated": truncated,
            "tree_text": "\n".join(lines),
            "drift": drift,
        }

    def list_workspace_directories(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return active tracked workspace directories that carry notable files or summaries."""
        dirs = self.container.directory_store.list_directories(only_existing=True)
        items: list[dict[str, Any]] = []
        for d in dirs:
            if not d.sample_files and not d.project_summary:
                continue
            items.append(
                {
                    "dir_id": d.dir_id,
                    "name": d.name,
                    "path": d.path,
                    "is_project": d.is_project,
                    "project_root": d.project_root,
                    "depth": d.depth,
                    "summary": d.project_summary,
                    "sample_files": list(d.sample_files[:14]),
                    "file_briefs": dict(d.file_briefs or {}),
                    "file_ranks": dict(d.file_ranks or {}),
                    "scoped_rules": list(d.scoped_rules or [])[:6],
                }
            )
        # Prioritize non-project workspace roots / shallow directories with notable loose files first
        items.sort(key=lambda x: (int(bool(x["project_root"])), int(x["depth"]), -len(x["sample_files"]), str(x["name"]).lower()))
        return items[:limit]

    def get_coverage_summary(self) -> dict[str, Any]:
        """Return explicit coverage & cold-start status so agents never confuse an empty graph with empty PC history."""
        all_days = self.container.summary_store.list_day_summaries()
        substantive_days = [d for d in all_days if d.events]
        filtered_only_days = [d.day for d in all_days if not d.events and d.record_count > 0]
        total_events = sum(len(d.events) for d in substantive_days)
        dirs = self.container.directory_store.list_directories(only_existing=True)
        projects_count = sum(1 for d in dirs if d.is_project)
        workspace_files_detected = sum(len(d.sample_files) for d in dirs)
        is_cold_start = total_events == 0
        has_workspace_inventory = bool(projects_count > 0 or workspace_files_detected > 0)

        coverage_warning: str | None = None
        coverage_note: str | None = None
        if is_cold_start:
            if has_workspace_inventory:
                coverage_note = (
                    "当前会话记忆图谱尚无已沉淀的实质会话事件（仅含测试/元查询的日期已被写门控过滤），"
                    "但目录层已实时核验并完整列出工作区项目与核心文件摘要。"
                    "回答宏观盘点问题时可直接基于 projects 与 workspace_directories 汇总作答，无需重复 glob/read；"
                    "仅当用户明确追问某文件的源码细节时再按需读取。"
                )
            else:
                coverage_warning = (
                    "当前记忆图谱尚无已沉淀的实质会话事件且未检测到工作区文件（可能为冷启动或尚未监听对应工作目录）。"
                    "图谱为空不代表本机无任何历史文件，建议结合 glob/read 检查工作区后再作结论。"
                )

        return {
            "total_events": total_events,
            "substantive_days": len(substantive_days),
            "filtered_only_days": filtered_only_days[:12],
            "earliest_day": substantive_days[-1].day if substantive_days else None,
            "latest_day": substantive_days[0].day if substantive_days else None,
            "projects_count": projects_count,
            "active_directories": len(dirs),
            "workspace_files_detected": workspace_files_detected,
            "is_cold_start": is_cold_start,
            "has_workspace_inventory": has_workspace_inventory,
            "coverage_note": coverage_note,
            "coverage_warning": coverage_warning,
        }

    def list_preferences(self, limit: int = 30) -> list[dict[str, Any]]:
        """Return all standing user preferences and anti-pattern constraints immune to time decay."""
        items: list[dict[str, Any]] = []
        for ev in self.container.summary_store.list_events():
            if ev.event_kind in {"preference", "constraint"}:
                items.append(
                    {
                        "event_id": ev.event_id,
                        "day": ev.day,
                        "event_kind": ev.event_kind,
                        "memory_layer": ev.memory_layer,
                        "title": ev.title,
                        "summary": ev.summary,
                        "decisions": ev.decisions[:4],
                        "related_paths": ev.related_paths[:4],
                    }
                )
                if len(items) >= limit:
                    break
        return items

    def list_procedural_playbooks(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return distilled Procedural Playbooks (pitfall -> verified fix) from Sleep-Time Compute."""
        from dsh_memgraph.domain.models import NodeType

        nodes = self.container.graph_store.list_nodes(node_type=NodeType.PROCEDURAL)
        nodes.sort(
            key=lambda n: (
                -int((n.properties or {}).get("support_count", 1)),
                -n.importance_score,
                n.node_id,
            )
        )
        return [
            {
                "node_id": n.node_id,
                "title": n.label,
                "summary": n.summary_text,
                "symptom": str((n.properties or {}).get("symptom") or ""),
                "remedy": str((n.properties or {}).get("remedy") or ""),
                "support_count": int((n.properties or {}).get("support_count", 1)),
                "project_id": n.project_id,
                "related_paths": n.related_paths_list[:4],
                "updated_at": n.updated_at,
            }
            for n in nodes[:limit]
        ]

    def list_foresight_items(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return EverMemOS pending future intents / reminders."""
        from dsh_memgraph.domain.models import NodeType

        nodes = self.container.graph_store.list_nodes(node_type=NodeType.FORESIGHT)
        nodes.sort(key=lambda n: (str(n.day or ""), n.node_id), reverse=True)
        return [
            {
                "node_id": n.node_id,
                "day": n.day,
                "label": n.label,
                "summary": n.summary_text,
                "status": str((n.properties or {}).get("status") or "open"),
                "source_event_id": (n.properties or {}).get("source_event_id"),
                "project_id": n.project_id,
            }
            for n in nodes[:limit]
        ]

    def get_scoped_rules_for_cwd(self, cwd: str | None) -> list[str]:
        """Anthropic Progressive Disclosure: return directory-scoped rules matching the active CWD ancestry."""
        if not cwd or not cwd.strip():
            return []
        cand = cwd.replace("\\", "/").rstrip("/").lower()
        dirs = self.container.directory_store.list_directories(only_existing=True)
        matched_dirs = []
        for d in dirs:
            if not d.scoped_rules:
                continue
            d_norm = d.path.replace("\\", "/").rstrip("/").lower()
            if cand == d_norm or cand.startswith(d_norm + "/"):
                matched_dirs.append((len(d_norm), d))
        matched_dirs.sort(key=lambda kv: kv[0])
        rules: list[str] = []
        for _, d in matched_dirs:
            for r in d.scoped_rules:
                if r not in rules:
                    rules.append(r)
        return rules[:8]

    def list_event_log(self, limit: int = 50) -> list[dict[str, Any]]:
        """Inspect the append-only Event-Sourced local-first projection log."""
        return self.container.graph_store.list_event_log(limit=limit)

    def export_memory_index_markdown(self, *, write_to_disk: bool = True) -> dict[str, Any]:
        """Filesystem-Native Memory projection: concise <=200-line MEMORY_INDEX.md human+agent overview."""
        lines: list[str] = [
            "# dsh-memgraph MEMORY_INDEX",
            f"- updated_at: {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        ]
        cov = self.get_coverage_summary()
        lines.append(
            f"- coverage: events={cov['total_events']}, days={cov['substantive_days']}, "
            f"projects={cov['projects_count']}, dirs={cov['active_directories']}"
        )

        prefs = self.list_preferences(limit=8)
        if prefs:
            lines.append("\n## Standing Preferences & Constraints")
            for p in prefs:
                lines.append(f"- [{p['event_kind']}] {p['summary'][:140]}")

        playbooks = self.list_procedural_playbooks(limit=8)
        if playbooks:
            lines.append("\n## Procedural Playbooks (Pitfalls -> Verified Fixes)")
            for pb in playbooks:
                lines.append(f"- ({pb['support_count']}x) {pb['summary'][:160]}")

        foresights = self.list_foresight_items(limit=8)
        if foresights:
            lines.append("\n## Pending Foresight & Reminders")
            for fi in foresights:
                lines.append(f"- [{fi['day'] or 'open'}] {fi['summary'][:150]}")

        projects = self.list_projects()[:10]
        if projects:
            lines.append("\n## Tracked Projects & Top Ranked Files")
            for p in projects:
                top_ranked = list((p.get("file_ranks") or {}).keys())[:4]
                hub_str = f" | hubs: {', '.join(top_ranked)}" if top_ranked else ""
                lines.append(f"- **{p['name']}** (`{p['path']}`): {str(p.get('summary') or '')[:120]}{hub_str}")

        days = [d for d in self.list_days() if d.events][:10]
        if days:
            lines.append("\n## Recent Substantive Days")
            for d in days:
                titles = "；".join(e.title for e in d.events[:3])
                lines.append(f"- **{d.day}** ({len(d.events)} events): {titles[:150]}")

        content = "\n".join(lines[:200]) + "\n"
        out_path = self.config.plugin_data_path / "MEMORY_INDEX.md"
        if write_to_disk:
            try:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(content, encoding="utf-8")
            except OSError:
                pass
        return {"path": str(out_path), "line_count": len(content.splitlines()), "content": content}

    def list_mcp_resources(self) -> list[dict[str, Any]]:
        """Enumerate live MCP Resources for subscription & zero-tool-loop reading."""
        return [
            {
                "uri": "memgraph://memory-index",
                "name": "MEMORY_INDEX.md",
                "description": "Concise <=200-line filesystem-native memory index (projects, playbooks, preferences, foresight, recent days).",
                "mimeType": "text/markdown",
            },
            {
                "uri": "memgraph://workspace/tree",
                "name": "Workspace Directory Map",
                "description": "Freshness-checked compact Tree-as-a-Map across all watched workspaces.",
                "mimeType": "text/plain",
            },
            {
                "uri": "memgraph://preferences",
                "name": "Standing Preferences & Constraints",
                "description": "Decay-exempt user preferences and negative constraints.",
                "mimeType": "application/json",
            },
            {
                "uri": "memgraph://procedural/playbooks",
                "name": "Procedural Playbooks",
                "description": "Sleep-Time distilled pitfall -> verified fix skills.",
                "mimeType": "application/json",
            },
            {
                "uri": "memgraph://foresight/pending",
                "name": "Pending Foresight Reminders",
                "description": "EverMemOS open future intentions, TODOs, and commitments.",
                "mimeType": "application/json",
            },
            {
                "uri": "memgraph://today",
                "name": "Today's Summary",
                "description": "Substantive events recorded for today's date.",
                "mimeType": "application/json",
            },
        ]

    def read_mcp_resource(self, uri: str) -> dict[str, Any]:
        """Read one MCP Resource URI and return MCP `contents` item."""
        clean = (uri or "").strip()
        if clean == "memgraph://memory-index":
            proj = self.export_memory_index_markdown(write_to_disk=False)
            return {"uri": clean, "mimeType": "text/markdown", "text": proj["content"]}
        if clean == "memgraph://workspace/tree":
            tree = self.build_directory_tree(max_depth=3, max_dirs=60, include_files=True, check_drift=True)
            return {"uri": clean, "mimeType": "text/plain", "text": tree["tree_text"]}
        if clean == "memgraph://preferences":
            return {"uri": clean, "mimeType": "application/json", "text": json.dumps(self.list_preferences(limit=30), ensure_ascii=False, indent=2)}
        if clean == "memgraph://procedural/playbooks":
            return {"uri": clean, "mimeType": "application/json", "text": json.dumps(self.list_procedural_playbooks(limit=25), ensure_ascii=False, indent=2)}
        if clean == "memgraph://foresight/pending":
            return {"uri": clean, "mimeType": "application/json", "text": json.dumps(self.list_foresight_items(limit=25), ensure_ascii=False, indent=2)}
        if clean == "memgraph://today":
            today_str = datetime.now().strftime("%Y-%m-%d")
            ds = self.get_day(today_str)
            payload = ds.to_dict() if ds else {"day": today_str, "events": [], "overview": f"{today_str} 暂无记录"}
            return {"uri": clean, "mimeType": "application/json", "text": json.dumps(payload, ensure_ascii=False, indent=2)}
        raise ValueError(f"Unknown MCP resource URI: {clean}")

    def register_watch_root(self, raw_path: str) -> dict[str, Any]:
        """Auto-register a newly observed valid workspace directory into watch_roots if not already covered."""
        cleaned = (raw_path or "").strip()
        if not cleaned:
            return {"added": False, "reason": "empty_path"}
        target = Path(cleaned).expanduser().resolve()
        if not target.exists() or not target.is_dir():
            return {"added": False, "reason": "not_a_directory", "path": str(target)}
        # Never watch raw_memory_dir or plugin_data_dir
        raw_dir = self.config.raw_memory_path
        data_dir = self.config.plugin_data_path
        if target == raw_dir or raw_dir in target.parents or target == data_dir or data_dir in target.parents:
            return {"added": False, "reason": "protected_dir", "path": str(target)}

        with self.container.write_lock:
            existing_roots = [Path(r).expanduser().resolve() for r in self.config.directory.watch_roots]
            for root in existing_roots:
                if target == root or root in target.parents:
                    return {"added": False, "reason": "already_covered", "covered_by": str(root)}
            self.config.directory.watch_roots.append(str(target))
            if self.config_path is not None:
                self.config.save(self.config_path)
            self.container.directory.scan_all()
        return {"added": True, "path": str(target), "watch_roots": list(self.config.directory.watch_roots)}

    def list_memories(
        self,
        *,
        limit: int = 50,
        event_kind: str | None = None,
        memory_layer: str | None = None,
        day: str | None = None,
    ) -> dict[str, Any]:
        """List stored memory events for Human-in-the-Loop review, editing, and deletion."""
        events = self.container.summary_store.list_events(day=day or None)
        out: list[dict[str, Any]] = []
        for ev in events:
            if event_kind and ev.event_kind != event_kind:
                continue
            ev_layer = getattr(ev, "memory_layer", None)
            if hasattr(ev_layer, "value"):
                ev_layer = ev_layer.value
            if memory_layer and str(ev_layer or "") != memory_layer:
                continue
            out.append(
                {
                    "event_id": ev.event_id,
                    "day": ev.day,
                    "event_kind": ev.event_kind,
                    "memory_layer": str(ev_layer or ""),
                    "source_origin": getattr(ev, "source_origin", "user_fact"),
                    "title": ev.title,
                    "summary": ev.summary,
                    "decisions": list(ev.decisions),
                    "pitfalls": list(getattr(ev, "pitfalls", [])),
                    "foresight_items": list(getattr(ev, "foresight_items", [])),
                    "related_paths": list(ev.related_paths),
                }
            )
            if len(out) >= max(1, min(200, int(limit))):
                break
        return {"count": len(out), "memories": out}

    def update_memory_event(
        self,
        event_id: str,
        *,
        title: str | None = None,
        summary: str | None = None,
        event_kind: str | None = None,
        decisions: list[str] | None = None,
        pitfalls: list[str] | None = None,
    ) -> dict[str, Any]:
        """Human-in-the-Loop edit: update a memory event across summary store, graph node, and search index."""
        eid = (event_id or "").strip()
        if not eid:
            raise ValueError("event_id is required")
        with self.container.write_lock:
            ev = self.container.summary_store.get_event(eid)
            if ev is None:
                return {"updated": False, "found": False, "event_id": eid}
            ds = self.container.summary_store.get_day_summary(ev.day)
            if ds is None:
                return {"updated": False, "found": False, "event_id": eid}

            target_ev = next((e for e in ds.events if e.event_id == eid), None)
            if target_ev is None:
                return {"updated": False, "found": False, "event_id": eid}

            if title is not None and title.strip():
                target_ev.title = title.strip()
            if summary is not None and summary.strip():
                target_ev.summary = summary.strip()
            if event_kind is not None and event_kind.strip():
                target_ev.event_kind = event_kind.strip()
            if decisions is not None:
                target_ev.decisions = [str(d).strip() for d in decisions if str(d).strip()]
            if pitfalls is not None and hasattr(target_ev, "pitfalls"):
                target_ev.pitfalls = [str(p).strip() for p in pitfalls if str(p).strip()]

            with self.container.graph_store.atomic():
                self.container.summary_store.save_day_summary(ds)
                node = self.container.graph_store.get_node(eid)
                if node is not None:
                    node.label = target_ev.title
                    node.properties["title"] = target_ev.title
                    node.properties["summary"] = target_ev.summary
                    node.properties["event_kind"] = target_ev.event_kind
                    node.properties["decisions"] = list(target_ev.decisions)
                    if hasattr(target_ev, "pitfalls"):
                        node.properties["pitfalls"] = list(target_ev.pitfalls)
                    self.container.graph_store.upsert_node(node)
                    body = " ".join(
                        [
                            target_ev.title,
                            target_ev.summary,
                            " ".join(target_ev.decisions),
                            " ".join(getattr(target_ev, "pitfalls", [])),
                            " ".join(target_ev.entities),
                            " ".join(target_ev.related_paths),
                        ]
                    )
                    self.container.search_index.upsert_document(
                        node_id=eid,
                        node_type=node.node_type.value,
                        scope=node.scope.value,
                        project_id=node.project_id,
                        day=node.day,
                        title=target_ev.title,
                        body=body,
                    )
            return {"updated": True, "found": True, "event": target_ev.to_dict()}

    def delete_memory_event(self, event_id: str) -> dict[str, Any]:
        """Human-in-the-Loop delete: remove a memory event cleanly from summary, graph, and search index."""
        eid = (event_id or "").strip()
        if not eid:
            raise ValueError("event_id is required")
        with self.container.write_lock:
            ev = self.container.summary_store.get_event(eid)
            if ev is None:
                return {"deleted": False, "found": False, "event_id": eid}
            ds = self.container.summary_store.get_day_summary(ev.day)
            with self.container.graph_store.atomic():
                if ds is not None:
                    ds.events = [e for e in ds.events if e.event_id != eid]
                    self.container.summary_store.save_day_summary(ds)
                self.container.graph_store.delete_node(eid)
                self.container.search_index.delete_document(eid)
            return {"deleted": True, "found": True, "event_id": eid}

    def __enter__(self) -> "DshMemGraphPlugin":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        self.cancel_all(reason="plugin_closed")
        self.container.close()

    def cancel_execution(
        self,
        *,
        run_id: str | None = None,
        request_id: str | None = None,
        session_id: str | None = None,
        reason: str = "user_cancelled",
    ) -> list[str]:
        """Request cooperative cancellation of matching active runs."""
        return self.container.trace_hub.cancel(
            run_id=run_id,
            request_id=request_id,
            session_id=session_id,
            reason=reason,
        )

    def cancel_all(self, reason: str = "shutdown") -> list[str]:
        """Request cooperative cancellation of all active runs (e.g. daemon shutdown)."""
        return self.container.trace_hub.cancel(reason=reason)

    # ------------------------------------------------------------------
    # Write Channel (L1 -> EventBus -> L2A) — serialized via single-writer lock
    # ------------------------------------------------------------------
    def sync(
        self,
        force: bool = False,
        *,
        session_id: str | None = None,
        request_id: str | None = None,
        traceparent: str | None = None,
        cancel_token: CancellationToken | None = None,
        step_delay_ms: int = 0,
    ) -> dict[str, Any]:
        """Run incremental directory reconciliation, daily summarization, and delta graph updates."""
        token = cancel_token or CancellationToken()
        token.raise_if_cancelled("s_trigger", policy="watermark_preserved")
        with self.container.write_lock, llm_usage_session(session_id):
            hub = self.container.trace_hub
            run_id = hub.start_run(
                PipelineKind.SYNC,
                title=f"增量同步 (force={force})",
                stage_defs=SYNC_STAGE_DEFS,
                step_delay_ms=step_delay_ms,
                session_id=session_id,
                traceparent=traceparent,
                otel_attributes={"mcp.method.name": "tools/call", "mcp.tool.name": "memory_sync"},
            )
            hub.register_cancellation(run_id, token, request_id=request_id)
            try:
                token.raise_if_cancelled("s_trigger", policy="watermark_preserved")
                hub.update_stage(run_id, "s_trigger", StageState.RUNNING, summary="启动同步流水线")
                hub.update_stage(run_id, "s_trigger", StageState.DONE, summary=f"force={force}")

                token.raise_if_cancelled("s_dir_scan", policy="watermark_preserved")
                hub.update_stage(run_id, "s_dir_scan", StageState.RUNNING, summary="扫描工作区目录树 & 项目根标记")
                dir_report = self.container.directory.scan_all(cancel_token=token)
                hub.update_stage(
                    run_id,
                    "s_dir_scan",
                    StageState.DONE,
                    summary=f"目录={dir_report['active_directories']} | 项目={dir_report['projects_detected']}",
                    metrics=dir_report,
                )

                token.raise_if_cancelled("s_sum_sync", policy="watermark_preserved")
                hub.update_stage(run_id, "s_sum_sync", StageState.RUNNING, summary="检查水位线并按天提炼重要事件")
                sum_delta = self.container.summarization.sync(force=force, cancel_token=token)
                git_ingested = self._sync_workspace_git_activity(cancel_token=token)
                sum_report = sum_delta.to_report()
                if git_ingested:
                    sum_report["git_milestone_events"] = git_ingested
                hub.update_stage(
                    run_id,
                    "s_sum_sync",
                    StageState.DONE,
                    summary=f"变更源={sum_report['sources_changed']} | 事件={sum_report['events_generated']}"
                    + (f" (+{git_ingested} 工作区提交)" if git_ingested else ""),
                    metrics=sum_report,
                )

                hub.update_stage(run_id, "s_event_bus", StageState.RUNNING, summary="EventBus 已投递 Delta 至 L2A")
                hub.update_stage(
                    run_id,
                    "s_event_bus",
                    StageState.DONE,
                    summary=f"投递目录/摘要 Delta (更新天数={len(sum_delta.updated_days)})",
                )

                stats = self.container.graph_store.get_stats()
                hub.update_stage(run_id, "s_graph_delta", StageState.RUNNING, summary="增量更新双时态节点与边")
                hub.update_stage(
                    run_id,
                    "s_graph_delta",
                    StageState.DONE,
                    summary=f"节点={stats['nodes_total']} | 活跃边={stats['edges_active_total']} | 失效边={stats['edges_invalidated']}",
                    metrics={
                        "nodes_total": stats["nodes_total"],
                        "edges_active_total": stats["edges_active_total"],
                        "edges_invalidated": stats["edges_invalidated"],
                    },
                )

                hub.update_stage(run_id, "s_search_index", StageState.RUNNING, summary="刷新 FTS5 / 向量检索索引")
                hub.update_stage(
                    run_id,
                    "s_search_index",
                    StageState.DONE,
                    summary=f"FTS5={'开启' if stats['fts5_enabled'] else '关闭'} | 向量={stats['indexed_vectors']}",
                    metrics={"fts5_enabled": stats["fts5_enabled"], "indexed_vectors": stats["indexed_vectors"]},
                )

                report: dict[str, Any] = {
                    "directory": dir_report,
                    "summarization": sum_report,
                    "graph": stats,
                    "run_id": run_id,
                }
                self.export_memory_index_markdown(write_to_disk=True)
                hub.update_stage(run_id, "s_done", StageState.DONE, summary="全量/增量同步完成")
                hub.finish_run(
                    run_id,
                    status="done",
                    result_summary={"events": sum_report["events_generated"], "nodes": stats["nodes_total"]},
                )
            except OperationCancelledError as exc:
                hub.mark_cancelled(
                    run_id,
                    exc.stage or "s_sum_sync",
                    policy=exc.policy,
                    reason=exc.reason,
                    partial_result=exc.partial_result,
                )
                raise
            except Exception as exc:
                hub.update_stage(run_id, "s_done", StageState.ERROR, summary=str(exc))
                hub.finish_run(run_id, status="error", result_summary={"error": str(exc)})
                raise

            if self.config.consolidation.auto_consolidate_on_sync:
                report["consolidation"] = self.consolidate(
                    session_id=session_id,
                    request_id=request_id,
                    cancel_token=token,
                    step_delay_ms=step_delay_ms,
                ).to_dict()
            return report

    def _sync_workspace_git_activity(self, *, cancel_token: CancellationToken | None = None) -> int:
        """Optionally ingest read-only Git commit milestones from detected projects into daily timelines."""
        if not self.config.directory.resolved_ingest_git_commits():
            return 0
        port = self.container.workspace_activity
        if port is None:
            return 0
        project_roots = [
            d.path for d in self.container.directory_store.list_directories(only_existing=True) if d.is_project
        ]
        if not project_roots:
            return 0
        git_events = port.collect_recent_events(project_roots)
        if not git_events:
            return 0

        by_day: dict[str, list[MemoryEvent]] = {}
        for ev in git_events:
            by_day.setdefault(ev.day, []).append(ev)

        today_str = datetime.now().strftime("%Y-%m-%d")
        updated_days: list[DaySummary] = []
        upserted_count = 0

        for day_str, day_git_events in sorted(by_day.items()):
            existing = self.container.summary_store.get_day_summary(day_str)
            merged_events = list(existing.events) if existing else []
            by_id = {e.event_id: idx for idx, e in enumerate(merged_events)}
            day_changed = False

            for gev in day_git_events:
                if gev.event_id in by_id:
                    old = merged_events[by_id[gev.event_id]]
                    if old.summary != gev.summary or old.source_turns != gev.source_turns:
                        merged_events[by_id[gev.event_id]] = gev
                        day_changed = True
                        upserted_count += 1
                else:
                    merged_events.append(gev)
                    by_id[gev.event_id] = len(merged_events) - 1
                    day_changed = True
                    upserted_count += 1

            if day_changed:
                merged_events.sort(key=lambda e: (-e.importance, e.event_id))
                top_titles = [e.title for e in merged_events[:4]]
                overview = f"{day_str} 共梳理 {len(merged_events)} 件实质事件：{'；'.join(top_titles)}"
                summary_obj = DaySummary(
                    day=day_str,
                    overview=overview,
                    events=merged_events,
                    source_files=list(existing.source_files) if existing else [],
                    record_count=existing.record_count if existing else len(day_git_events),
                    status=existing.status if existing else (DayStatus.ACTIVE if day_str == today_str else DayStatus.FINALIZED),
                )
                self.container.summary_store.save_day_summary(summary_obj)
                updated_days.append(summary_obj)

        if updated_days:
            self.container.delta_builder.apply_summarization_delta(
                SummarizationDelta(
                    updated_days=updated_days,
                    sources_scanned=len(project_roots),
                    sources_changed=len(updated_days),
                    cancel_token=cancel_token,
                )
            )
        return upserted_count

    def start_watching(self) -> str:
        return self.container.directory.start_watching()

    def stop_watching(self) -> None:
        self.container.directory.stop_watching()

    # ------------------------------------------------------------------
    # Consolidation Channel (L2C offline hygiene) — serialized via single-writer lock
    # ------------------------------------------------------------------
    def consolidate(
        self,
        *,
        session_id: str | None = None,
        request_id: str | None = None,
        traceparent: str | None = None,
        cancel_token: CancellationToken | None = None,
        step_delay_ms: int = 0,
    ) -> ConsolidationReport:
        token = cancel_token or CancellationToken()
        token.raise_if_cancelled("c_trigger", policy="checkpoint_paused")
        with self.container.write_lock, llm_usage_session(session_id):
            hub = self.container.trace_hub
            run_id = hub.start_run(
                PipelineKind.CONSOLIDATE,
                title="后台图谱治理 (Consolidation)",
                stage_defs=CONSOLIDATE_STAGE_DEFS,
                step_delay_ms=step_delay_ms,
                session_id=session_id,
                traceparent=traceparent,
                otel_attributes={"mcp.method.name": "tools/call", "mcp.tool.name": "memory_consolidate"},
            )
            hub.register_cancellation(run_id, token, request_id=request_id)
            try:
                token.raise_if_cancelled("c_trigger", policy="checkpoint_paused")
                hub.update_stage(run_id, "c_trigger", StageState.RUNNING, summary="启动 L2C 治理管线")
                hub.update_stage(run_id, "c_trigger", StageState.DONE, summary="准备执行消歧/聚类/衰减/Sleep-Time")
                report = self.container.consolidation.run(cancel_token=token)
                self.export_memory_index_markdown(write_to_disk=True)
                hub.update_stage(run_id, "c_done", StageState.DONE, summary="图谱治理完成", metrics=report.to_dict())
                hub.finish_run(run_id, status="done", result_summary=report.to_dict())
                return report
            except OperationCancelledError as exc:
                hub.mark_cancelled(
                    run_id,
                    exc.stage or "c_entity",
                    policy=exc.policy,
                    reason=exc.reason,
                    partial_result=exc.partial_result,
                )
                raise
            except Exception as exc:
                hub.update_stage(run_id, "c_done", StageState.ERROR, summary=str(exc))
                hub.finish_run(run_id, status="error", result_summary={"error": str(exc)})
                raise

    # ------------------------------------------------------------------
    # Read Channel (L4 strictly read-only) — lock-free concurrent execution under SQLite WAL
    # ------------------------------------------------------------------
    def query(
        self,
        query: str,
        *,
        session_id: str | None = None,
        request_id: str | None = None,
        traceparent: str | None = None,
        cancel_token: CancellationToken | None = None,
        cwd: str | None = None,
        active_project: str | None = None,
        active_day: str | None = None,
        as_of: str | None = None,
        include_invalidated: bool = False,
        hydrate: bool = False,
        hydrate_context_lines: int = 3,
        top_k: int = 8,
        force_strategy: QueryStrategy | str | None = None,
        step_delay_ms: int = 0,
    ) -> QueryResult:
        token = cancel_token or CancellationToken()
        parsed_strategy: QueryStrategy | None = None
        if isinstance(force_strategy, QueryStrategy):
            parsed_strategy = force_strategy
        elif isinstance(force_strategy, str) and force_strategy:
            parsed_strategy = QueryStrategy(force_strategy)

        ctx = QueryContext(
            query=query,
            session_id=session_id,
            cwd=cwd,
            active_project=active_project,
            active_day=active_day,
            as_of=as_of,
            include_invalidated=include_invalidated,
            hydrate=hydrate,
            hydrate_context_lines=hydrate_context_lines,
            top_k=top_k,
            force_strategy=parsed_strategy,
            traceparent=traceparent,
            cancel_token=token,
        )
        hub = self.container.trace_hub
        run_id = hub.start_run(
            PipelineKind.QUERY,
            title=query[:60],
            stage_defs=QUERY_STAGE_DEFS,
            step_delay_ms=step_delay_ms,
            session_id=session_id,
            traceparent=traceparent,
            otel_attributes={"mcp.method.name": "tools/call", "mcp.tool.name": "memory_query"},
        )
        hub.register_cancellation(run_id, token, request_id=request_id)
        try:
            token.raise_if_cancelled("q_request", policy="immediate_abort")
            hub.update_stage(
                run_id,
                "q_request",
                StageState.DONE,
                summary=f"query='{query[:40]}'",
                metrics={"session_id": session_id, "cwd": cwd, "top_k": top_k, "hydrate": hydrate},
            )
            result = self.container.retrieval.query(ctx)
            run_snap = hub.get_run(run_id)
            if run_snap and run_snap.get("trace_id"):
                result.decision.trace_id = str(run_snap["trace_id"])
            # Normalize related_paths (strip markdown/CJK wrapper artifacts) and annotate stale_paths
            for hit in result.hits:
                clean_paths: list[str] = []
                stale: list[str] = []
                for rp in hit.related_paths:
                    raw_p = str(rp or "").strip().strip("`'\"()[]<>（）【】《》“”‘’").rstrip(".,;:!?)]}'\"`）】，。；：！？》”’")
                    if not raw_p:
                        continue
                    if raw_p not in clean_paths:
                        clean_paths.append(raw_p)
                    try:
                        p_obj = Path(raw_p)
                        if p_obj.is_absolute() and not p_obj.exists() and raw_p not in stale:
                            stale.append(raw_p)
                    except OSError:
                        continue
                hit.related_paths = clean_paths
                hit.stale_paths = stale
            hub.update_stage(
                run_id,
                "q_output",
                StageState.DONE,
                summary=f"返回 {len(result.hits)} 条结果 | strategy={result.decision.strategy.value}",
                metrics={
                    "hit_count": len(result.hits),
                    "strategy": result.decision.strategy.value,
                    "escalated": result.decision.escalated_to_global,
                },
            )
            hub.finish_run(
                run_id,
                status="done",
                result_summary={
                    "strategy": result.decision.strategy.value,
                    "escalated": result.decision.escalated_to_global,
                    "hits": len(result.hits),
                },
            )
            # Physically isolated recall audit (never written to memory_events or graph_nodes)
            try:
                self.container.summary_store.record_recall_audit(
                    {
                        "session_id": session_id,
                        "query": query,
                        "strategy": result.decision.strategy.value,
                        "detected_days": list(result.decision.detected_days),
                        "hit_count": len(result.hits),
                        "top_event_ids": [
                            h.node_id for h in result.hits if h.node_type == "event"
                        ][:6],
                    }
                )
            except Exception:
                pass
            return result
        except OperationCancelledError as exc:
            hub.mark_cancelled(
                run_id,
                exc.stage or "q_request",
                policy=exc.policy,
                reason=exc.reason,
                partial_result=exc.partial_result,
            )
            raise
        except Exception as exc:
            hub.update_stage(run_id, "q_output", StageState.ERROR, summary=str(exc))
            hub.finish_run(run_id, status="error", result_summary={"error": str(exc)})
            raise

    # ------------------------------------------------------------------
    # Execution Telemetry Queries (session-scoped for multi-session DSH UI)
    # ------------------------------------------------------------------
    def get_execution_status(self, session_id: str | None = None) -> dict[str, Any]:
        return self.container.trace_hub.get_status(session_id=session_id)

    def list_execution_runs(self, limit: int = 30, session_id: str | None = None) -> list[dict[str, Any]]:
        return self.container.trace_hub.list_runs(limit=limit, session_id=session_id)

    def get_execution_run(self, run_id: str) -> dict[str, Any] | None:
        return self.container.trace_hub.get_run(run_id)

    def fetch_event_detail(self, event_id: str, context_lines: int = 3) -> dict[str, Any]:
        return self.container.retrieval.fetch_event_detail(event_id, context_lines=context_lines)

    def fetch_pointer_detail(self, pointer: ProvenancePointer, context_lines: int = 3) -> str:
        return self.container.retrieval.fetch_pointer_detail(pointer, context_lines=context_lines)

    # ------------------------------------------------------------------
    # Inspection & Observability
    # ------------------------------------------------------------------
    def list_days(self) -> list[DaySummary]:
        return self.container.summary_store.list_day_summaries()

    def get_day(self, day: str) -> DaySummary | None:
        return self.container.summary_store.get_day_summary(day)

    def list_recall_audit(self, limit: int = 30) -> list[dict[str, Any]]:
        """List recent recall telemetry from the physically isolated recall_audit table."""
        return self.container.summary_store.list_recall_audit(limit=limit)

    def export_portable_bundle(self, output_path: str | Path | None = None) -> dict[str, Any]:
        """Export a machine-portable JSON memory snapshot for cross-PC / cross-sandbox sync."""
        substantive_days = [d for d in self.container.summary_store.list_day_summaries() if d.events]
        exported_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        days_payload: list[dict[str, Any]] = []
        total_events = 0
        for ds in substantive_days:
            evs = [ev.to_dict() for ev in ds.events]
            total_events += len(evs)
            days_payload.append(
                {
                    "day": ds.day,
                    "overview": ds.overview,
                    "status": ds.status.value,
                    "events": evs,
                }
            )
        bundle = {
            "version": "dsh-memgraph-bundle-v1",
            "exported_at": exported_at,
            "total_days": len(days_payload),
            "total_events": total_events,
            "preferences": self.list_preferences(limit=50),
            "days": days_payload,
        }
        if output_path is not None:
            target = Path(output_path).expanduser().resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
            return {
                "ok": True,
                "output_path": str(target),
                "total_days": len(days_payload),
                "total_events": total_events,
                "exported_at": exported_at,
            }
        return bundle

    def import_portable_bundle(self, source: str | Path | dict[str, Any]) -> dict[str, Any]:
        """Idempotently merge a portable memory bundle from another PC/sandbox into this local graph."""
        if isinstance(source, (str, Path)):
            path = Path(source).expanduser().resolve()
            if not path.exists() or not path.is_file():
                raise ValueError(f"Bundle file not found: {path}")
            bundle = json.loads(path.read_text(encoding="utf-8"))
        elif isinstance(source, dict):
            bundle = source
        else:
            raise ValueError("Unsupported bundle source type")

        if str(bundle.get("version") or "") != "dsh-memgraph-bundle-v1":
            raise ValueError(f"Unsupported bundle version: {bundle.get('version')}")

        imported_events = 0
        skipped_duplicates = 0
        updated_days: list[DaySummary] = []

        with self.container.write_lock:
            for day_entry in bundle.get("days", []):
                if not isinstance(day_entry, dict):
                    continue
                day_str = str(day_entry.get("day") or "").strip()
                raw_events = day_entry.get("events") or []
                if not day_str or not isinstance(raw_events, list):
                    continue

                existing = self.container.summary_store.get_day_summary(day_str)
                merged_events = list(existing.events) if existing else []
                existing_ids = {e.event_id for e in merged_events}
                existing_title_keys = {(e.day, e.title.strip().lower()) for e in merged_events}
                day_changed = False

                for ev_dict in raw_events:
                    if not isinstance(ev_dict, dict):
                        continue
                    ev = MemoryEvent.from_dict(ev_dict)
                    title_key = (ev.day, ev.title.strip().lower())
                    if ev.event_id in existing_ids or title_key in existing_title_keys:
                        skipped_duplicates += 1
                        continue
                    merged_events.append(ev)
                    existing_ids.add(ev.event_id)
                    existing_title_keys.add(title_key)
                    imported_events += 1
                    day_changed = True

                if day_changed:
                    merged_events.sort(key=lambda e: (-e.importance, e.event_id))
                    top_titles = [e.title for e in merged_events[:4]]
                    overview = (
                        existing.overview
                        if existing and existing.events
                        else str(day_entry.get("overview") or f"{day_str} 导入 {len(merged_events)} 件历史事件：{'；'.join(top_titles)}")
                    )
                    if existing and existing.events:
                        overview = f"{day_str} 共梳理 {len(merged_events)} 件事件（含跨机导入）：{'；'.join(top_titles)}"
                    summary_obj = DaySummary(
                        day=day_str,
                        overview=overview,
                        events=merged_events,
                        source_files=list(existing.source_files) if existing else ["portable-bundle"],
                        record_count=(existing.record_count if existing else 0) + len(raw_events),
                        status=existing.status if existing else DayStatus.FINALIZED,
                    )
                    self.container.summary_store.save_day_summary(summary_obj)
                    updated_days.append(summary_obj)

            if updated_days:
                self.container.delta_builder.apply_summarization_delta(
                    SummarizationDelta(
                        updated_days=updated_days,
                        sources_scanned=len(updated_days),
                        sources_changed=len(updated_days),
                    )
                )

        return {
            "ok": True,
            "days_updated": [d.day for d in updated_days],
            "events_imported": imported_events,
            "duplicates_skipped": skipped_duplicates,
        }

    def list_communities(self) -> list[CommunitySummary]:
        return self.container.graph_store.list_communities()

    def list_fact_claims(
        self,
        *,
        only_valid: bool = False,
        as_of: str | None = None,
    ) -> list[TemporalGraphEdge]:
        return self.container.graph_store.list_edges(
            edge_type=EdgeType.FACT_CLAIM,
            only_valid=only_valid,
            as_of=as_of,
            include_archived=False,
        )

    def get_stats(self) -> dict[str, Any]:
        stats = dict(self.container.graph_store.get_stats())
        try:
            projects = self.list_projects()
            with_ev = sum(1 for p in projects if int(p.get("event_count", 0)) > 0)
            stats["projects_with_events"] = with_ev
            stats["skeleton_only_projects"] = max(0, len(projects) - with_ev)
            stats["events_per_active_project"] = (
                round(int(stats.get("memory_events", 0)) / with_ev, 2) if with_ev > 0 else 0.0
            )
        except Exception:
            pass
        return stats

    def export_mermaid(
        self,
        scope: RelationScope | str | None = None,
        project_id: str | None = None,
        only_valid: bool = True,
        max_nodes: int = 40,
    ) -> str:
        parsed_scope: RelationScope | None = None
        if isinstance(scope, RelationScope):
            parsed_scope = scope
        elif isinstance(scope, str) and scope:
            parsed_scope = RelationScope(scope)
        return self.container.scope_view.export_mermaid(
            scope=parsed_scope,
            project_id=project_id,
            only_valid=only_valid,
            max_nodes=max_nodes,
        )

    def export_graph_data(
        self,
        *,
        scope: RelationScope | str | None = None,
        project_id: str | None = None,
        include_invalidated: bool = False,
        max_nodes: int = 320,
    ) -> dict[str, Any]:
        """Return structured JSON nodes, edges, and summary counts for the interactive 3D Graph UI."""
        parsed_scope: RelationScope | None = None
        if isinstance(scope, RelationScope):
            parsed_scope = scope
        elif isinstance(scope, str) and scope.strip():
            parsed_scope = RelationScope(scope.strip().lower())

        all_nodes = self.container.graph_store.list_nodes(
            scope=parsed_scope,
            project_id=project_id or None,
        )
        all_edges = self.container.graph_store.list_edges(
            scope=parsed_scope,
            only_valid=not include_invalidated,
            include_archived=False,
        )

        # Compute full graph degree map before capping so hub nodes are always preserved
        node_map = {n.node_id: n for n in all_nodes}
        valid_edges = [e for e in all_edges if e.source_id in node_map and e.target_id in node_map]
        degree_map: dict[str, int] = {nid: 0 for nid in node_map}
        for e in valid_edges:
            degree_map[e.source_id] = degree_map.get(e.source_id, 0) + 1
            degree_map[e.target_id] = degree_map.get(e.target_id, 0) + 1

        type_priority = {
            "project": 6,
            "workspace": 5,
            "procedural": 4,
            "community": 4,
            "foresight": 3,
            "event": 3,
            "day": 2,
            "directory": 1,
            "entity": 0,
        }
        cap = max(20, min(int(max_nodes), 800))
        if len(all_nodes) > cap:
            ranked_nodes = sorted(
                all_nodes,
                key=lambda n: (
                    -type_priority.get(n.node_type.value, 0),
                    -degree_map.get(n.node_id, 0),
                    -n.importance_score,
                    n.node_id,
                ),
            )[:cap]
        else:
            ranked_nodes = all_nodes

        kept_ids = {n.node_id for n in ranked_nodes}
        kept_edges = [e for e in valid_edges if e.source_id in kept_ids and e.target_id in kept_ids]

        by_type: dict[str, int] = {}
        by_scope: dict[str, int] = {}
        nodes_payload: list[dict[str, Any]] = []
        for n in ranked_nodes:
            nt = n.node_type.value
            sc = n.scope.value
            by_type[nt] = by_type.get(nt, 0) + 1
            by_scope[sc] = by_scope.get(sc, 0) + 1
            props = n.properties or {}
            nodes_payload.append(
                {
                    "id": n.node_id,
                    "type": nt,
                    "label": n.label,
                    "scope": sc,
                    "project_id": n.project_id,
                    "day": n.day,
                    "occurred_at": props.get("occurred_at") or None,
                    "event_kind": props.get("event_kind") or None,
                    "source_origin": props.get("source_origin") or None,
                    "summary": n.summary_text[:360],
                    "importance": round(n.importance_score, 3),
                    "path": n.path_str,
                    "pitfalls": list(props.get("pitfalls") or [])[:4],
                    "process_steps": list(props.get("process_steps") or [])[:4],
                    "decisions": list(props.get("decisions") or [])[:4],
                    "related_paths": n.related_paths_list[:6],
                    "aliases": list(n.aliases or [])[:6],
                    "degree": degree_map.get(n.node_id, 0),
                }
            )

        invalidated_count = 0
        edges_payload: list[dict[str, Any]] = []
        for e in kept_edges:
            is_inv = bool(e.invalid_at)
            if is_inv:
                invalidated_count += 1
            predicate = None
            if isinstance(e.properties, dict) and e.properties.get("predicate"):
                predicate = str(e.properties["predicate"])
            edges_payload.append(
                {
                    "id": e.edge_id,
                    "source": e.source_id,
                    "target": e.target_id,
                    "type": e.edge_type.value,
                    "scope": e.scope.value,
                    "graph_view": e.graph_view.value if e.graph_view else "semantic",
                    "weight": round(float(e.weight), 3),
                    "support_count": int(e.support_count or 1),
                    "valid_at": e.valid_at,
                    "invalid_at": e.invalid_at,
                    "is_invalidated": is_inv,
                    "predicate": predicate,
                }
            )

        return {
            "nodes": nodes_payload,
            "edges": edges_payload,
            "stats": {
                "total_nodes": len(all_nodes),
                "total_edges": len(valid_edges),
                "returned_nodes": len(nodes_payload),
                "returned_edges": len(edges_payload),
                "invalidated_edges": invalidated_count,
                "by_type": by_type,
                "by_scope": by_scope,
            },
        }
