"""L1B: DirectoryService — real-time spatial topology tracker emitting DirectoryDelta."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Callable

from dsh_memgraph.domain.cancellation import NEVER_CANCELLED, CancellationToken
from dsh_memgraph.domain.config import DirectoryConfig
from dsh_memgraph.domain.events import (
    DirectoryChangeKind,
    DirectoryDelta,
    DirectoryDeltaItem,
)
from dsh_memgraph.domain.models import DirectoryNode
from dsh_memgraph.domain.ports import DirectoryStorePort, FSWatcherPort
from dsh_memgraph.ingestion.directory.coalescer import DirectoryEventCoalescer
from dsh_memgraph.ingestion.directory.matcher import (
    collect_file_briefs,
    collect_notable_files,
    compute_directory_file_ranks,
    compute_directory_fingerprint,
    detect_project_markers,
    extract_scoped_rules,
    get_dir_inode,
    infer_directory_role,
    load_local_ignore_patterns,
    make_dir_id,
    normalize_path,
    should_ignore_name,
    should_ignore_path,
)


DirectoryDeltaPublisher = Callable[[DirectoryDelta], None]


class DirectoryService:
    """L1B Write Channel: maintains live Workspace -> Project -> Directory topology.

    Strict Boundary:
    - Never reads file source code for semantics (only marker existence and ignore files).
    - Never reads dsh raw memory logs.
    - Never mutates the knowledge graph directly (emits DirectoryDelta to L2A instead).
    """

    def __init__(
        self,
        config: DirectoryConfig,
        store: DirectoryStorePort,
        watcher: FSWatcherPort | None = None,
        on_delta: DirectoryDeltaPublisher | None = None,
        excluded_paths: list[str] | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.watcher = watcher
        self._on_delta = on_delta
        self._excluded_paths: list[Path] = [
            Path(p).expanduser().resolve() for p in (excluded_paths or []) if str(p).strip()
        ]
        self._coalescer = DirectoryEventCoalescer(
            debounce_ms=config.debounce_ms,
            on_flush=self.apply_coalesced_items,
        )
        self._last_drift_check_monotonic: float = 0.0

    def _is_excluded(self, candidate: Path) -> bool:
        if not self._excluded_paths:
            return False
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        for ex in self._excluded_paths:
            if resolved == ex or ex in resolved.parents:
                return True
        return False

    def scan_all(self, cancel_token: CancellationToken | None = None) -> dict[str, Any]:
        """Full reconciliation scan across all configured watch_roots."""
        token = cancel_token or NEVER_CANCELLED
        all_upserted: list[DirectoryNode] = []
        all_removed_ids: list[str] = []
        projects_detected = 0

        for raw_root in self.config.watch_roots:
            token.raise_if_cancelled("s_dir_scan", policy="watermark_preserved")
            root = Path(raw_root).expanduser().resolve()
            if not root.exists() or not root.is_dir():
                continue
            upserted, removed, proj_cnt = self._scan_root(root, cancel_token=token)
            all_upserted.extend(upserted)
            all_removed_ids.extend(r.dir_id for r in removed)
            projects_detected += proj_cnt

        token.raise_if_cancelled("s_dir_scan", policy="watermark_preserved")
        delta = DirectoryDelta(
            upserted=all_upserted,
            removed_dir_ids=all_removed_ids,
            full_sync=True,
            cancel_token=cancel_token,
        )
        if self._on_delta is not None:
            self._on_delta(delta)

        self._last_drift_check_monotonic = time.monotonic()
        return {
            "roots_scanned": len(self.config.watch_roots),
            "active_directories": len(all_upserted),
            "projects_detected": projects_detected,
            "directories_removed": len(all_removed_ids),
        }

    def detect_external_drift(
        self,
        *,
        ttl_seconds: float = 5.0,
        force: bool = False,
    ) -> dict[str, Any]:
        """Fast read-only Stat-Merkle check detecting out-of-band modifications outside the Agent.

        Returns which watch_roots and directories were added, removed, or modified without
        mutating SQLite or graph state yet (caller decides whether to rescan under write_lock).
        """
        now_mono = time.monotonic()
        if not force and ttl_seconds > 0 and (now_mono - self._last_drift_check_monotonic) < ttl_seconds:
            return {
                "checked": False,
                "skipped_ttl": True,
                "drift_detected": False,
                "drifted_roots": [],
                "added_dirs": [],
                "removed_dirs": [],
                "modified_dirs": [],
                "duration_ms": 0.0,
            }

        t0 = time.perf_counter()
        cached_dirs = self.store.list_directories(only_existing=True)
        cached_by_root: dict[str, dict[str, DirectoryNode]] = {}
        for d in cached_dirs:
            cached_by_root.setdefault(d.root_path, {})[d.path] = d

        drifted_roots: list[str] = []
        added_dirs: list[str] = []
        removed_dirs: list[str] = []
        modified_dirs: list[str] = []

        for raw_root in self.config.watch_roots:
            root = Path(raw_root).expanduser().resolve()
            root_str = str(root)
            cached_map = cached_by_root.get(root_str, {})
            if not root.exists() or not root.is_dir():
                if cached_map:
                    drifted_roots.append(root_str)
                    removed_dirs.extend(sorted(cached_map.keys()))
                continue

            live_fps = self._probe_root_fingerprints(root)
            live_paths = set(live_fps.keys())
            cached_paths = set(cached_map.keys())

            root_added = sorted(live_paths - cached_paths)
            root_removed = sorted(cached_paths - live_paths)
            root_modified: list[str] = []
            for p in sorted(live_paths & cached_paths):
                live_mtime, live_fp = live_fps[p]
                cnode = cached_map[p]
                if not cnode.content_fingerprint or cnode.content_fingerprint != live_fp or cnode.dir_mtime_ns != live_mtime:
                    root_modified.append(p)

            if root_added or root_removed or root_modified:
                drifted_roots.append(root_str)
                added_dirs.extend(root_added)
                removed_dirs.extend(root_removed)
                modified_dirs.extend(root_modified)

        self._last_drift_check_monotonic = time.monotonic()
        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "checked": True,
            "skipped_ttl": False,
            "drift_detected": bool(drifted_roots),
            "drifted_roots": drifted_roots,
            "added_dirs": added_dirs[:40],
            "removed_dirs": removed_dirs[:40],
            "modified_dirs": modified_dirs[:40],
            "duration_ms": dur_ms,
        }

    def rescan_roots(
        self,
        roots: list[str],
        *,
        cancel_token: CancellationToken | None = None,
    ) -> dict[str, Any]:
        """Incrementally rescan only the specified drifted watch_roots and emit DirectoryDelta."""
        token = cancel_token or NEVER_CANCELLED
        all_upserted: list[DirectoryNode] = []
        all_removed_ids: list[str] = []
        projects_detected = 0

        for raw_root in roots:
            token.raise_if_cancelled("s_dir_scan", policy="watermark_preserved")
            root = Path(raw_root).expanduser().resolve()
            root_str = str(root)
            if not root.exists() or not root.is_dir():
                removed = self.store.mark_missing(root_str, set())
                all_removed_ids.extend(r.dir_id for r in removed)
                continue
            upserted, removed, proj_cnt = self._scan_root(root, cancel_token=token)
            all_upserted.extend(upserted)
            all_removed_ids.extend(r.dir_id for r in removed)
            projects_detected += proj_cnt

        delta = DirectoryDelta(
            upserted=all_upserted,
            removed_dir_ids=all_removed_ids,
            full_sync=False,
            cancel_token=cancel_token,
        )
        if self._on_delta is not None and (delta.upserted or delta.removed_dir_ids):
            self._on_delta(delta)

        self._last_drift_check_monotonic = time.monotonic()
        return {
            "roots_rescanned": len(roots),
            "active_directories": len(all_upserted),
            "projects_detected": projects_detected,
            "directories_removed": len(all_removed_ids),
        }

    def _probe_root_fingerprints(self, root: Path) -> dict[str, tuple[int, str]]:
        """Ultra-fast os.scandir() traversal computing (dir_mtime_ns, content_fingerprint) per directory."""
        root_resolved = root.resolve()
        root_str = str(root_resolved)
        base_depth = len(root_resolved.parts)
        results: dict[str, tuple[int, str]] = {}
        ignore_stack: dict[str, list[str]] = {root_str: list(self.config.ignore_patterns)}

        stack: list[Path] = [root_resolved]
        while stack:
            current = stack.pop()
            current_str = str(current)
            depth = len(current.parts) - base_depth
            parent_patterns = ignore_stack.get(str(current.parent), list(self.config.ignore_patterns))
            cur_patterns = list(parent_patterns)
            if self.config.respect_gitignore:
                extra = load_local_ignore_patterns(current)
                if extra:
                    cur_patterns.extend(extra)
            ignore_stack[current_str] = cur_patterns

            child_dirs: list[Path] = []
            try:
                with os.scandir(current) as it:
                    for entry in it:
                        try:
                            if not entry.is_dir(follow_symlinks=False):
                                continue
                        except OSError:
                            continue
                        if should_ignore_name(entry.name, cur_patterns):
                            continue
                        child_path = Path(entry.path)
                        if self._is_excluded(child_path):
                            continue
                        if depth < self.config.max_depth:
                            child_dirs.append(child_path)
            except OSError:
                continue

            results[current_str] = compute_directory_fingerprint(
                current,
                cur_patterns,
                child_dir_names=[c.name for c in child_dirs],
            )
            stack.extend(child_dirs)

        return results

    def start_watching(self) -> str:
        if self.watcher is None:
            return "disabled"
        return self.watcher.start(
            self.config.watch_roots,
            self._coalescer.submit,
            should_ignore=lambda name: should_ignore_name(name, self.config.ignore_patterns),
        )

    def stop_watching(self) -> None:
        self._coalescer.stop()
        if self.watcher is not None:
            self.watcher.stop()

    def apply_coalesced_items(self, items: list[DirectoryDeltaItem]) -> DirectoryDelta:
        """Apply a coalesced batch of FS changes and emit a DirectoryDelta to L2A."""
        applied_items: list[DirectoryDeltaItem] = []
        upserted_map: dict[str, DirectoryNode] = {}
        removed_ids: set[str] = set()
        roots_to_rescan: set[Path] = set()

        for item in items:
            root = Path(item.root_path).resolve()
            target = Path(item.path)
            if self._is_excluded(target) or should_ignore_path(target, root, self.config.ignore_patterns):
                continue

            if item.kind == DirectoryChangeKind.MOVED and item.dest_path:
                dest = Path(item.dest_path)
                if should_ignore_path(dest, root, self.config.ignore_patterns):
                    roots_to_rescan.add(root)
                else:
                    migrated = self.store.rename_directory(
                        normalize_path(item.path),
                        normalize_path(item.dest_path),
                    )
                    if migrated:
                        for dir_id, _old_p, new_p in migrated:
                            node = self.store.get_by_path(new_p)
                            if node is not None:
                                upserted_map[node.dir_id] = node
                        applied_items.append(item)
                    else:
                        roots_to_rescan.add(root)
            else:
                roots_to_rescan.add(root)
                applied_items.append(item)

        for root in roots_to_rescan:
            if root.exists() and root.is_dir():
                upserted, removed, _ = self._scan_root(root)
                for n in upserted:
                    upserted_map[n.dir_id] = n
                for r in removed:
                    removed_ids.add(r.dir_id)

        delta = DirectoryDelta(
            items=applied_items,
            upserted=list(upserted_map.values()),
            removed_dir_ids=sorted(removed_ids),
            full_sync=False,
        )
        if self._on_delta is not None and (delta.upserted or delta.removed_dir_ids or delta.items):
            self._on_delta(delta)
        return delta

    def resolve_path(self, raw_path: str) -> DirectoryNode | None:
        """Resolve any absolute/relative path or directory name to the closest tracked DirectoryNode."""
        if not raw_path:
            return None
        directories = self.store.list_directories(only_existing=True)
        if not directories:
            return None

        candidate_norm = raw_path.replace("\\", "/").rstrip("/").lower()
        try:
            resolved_norm = str(Path(raw_path).expanduser().resolve()).replace("\\", "/").rstrip("/").lower()
        except OSError:
            resolved_norm = candidate_norm

        best_prefix: DirectoryNode | None = None
        best_len = -1
        for entry in directories:
            entry_norm = entry.path.replace("\\", "/").rstrip("/").lower()
            for probe in (resolved_norm, candidate_norm):
                if probe == entry_norm or probe.startswith(entry_norm + "/"):
                    if len(entry_norm) > best_len:
                        best_prefix = entry
                        best_len = len(entry_norm)
        if best_prefix is not None:
            return best_prefix

        for entry in sorted(directories, key=lambda d: (-int(d.is_project), d.depth)):
            entry_norm = entry.path.replace("\\", "/").rstrip("/").lower()
            if entry_norm.endswith("/" + candidate_norm) or entry.name.lower() == candidate_norm:
                return entry
        return None

    def _scan_root(
        self,
        root: Path,
        *,
        cancel_token: CancellationToken | None = None,
    ) -> tuple[list[DirectoryNode], list[DirectoryNode], int]:
        token = cancel_token or NEVER_CANCELLED
        root_resolved = root.resolve()
        root_str = str(root_resolved)
        base_depth = len(root_resolved.parts)
        active_paths: set[str] = set()
        project_roots: dict[str, str] = {}
        upserted: list[DirectoryNode] = []
        projects_detected = 0

        ignore_stack: dict[str, list[str]] = {root_str: list(self.config.ignore_patterns)}

        for dirpath, dirnames, _filenames in os.walk(root_resolved):
            token.raise_if_cancelled("s_dir_scan", policy="watermark_preserved")
            current = Path(dirpath)
            current_str = str(current)
            depth = len(current.parts) - base_depth

            # Inherit parent ignore patterns + optional directory-local .gitignore
            parent_patterns = ignore_stack.get(str(current.parent), list(self.config.ignore_patterns))
            cur_patterns = list(parent_patterns)
            if self.config.respect_gitignore:
                extra = load_local_ignore_patterns(current)
                if extra:
                    cur_patterns.extend(extra)
            ignore_stack[current_str] = cur_patterns

            dirnames[:] = [
                d
                for d in dirnames
                if not should_ignore_name(d, cur_patterns)
                and not self._is_excluded(current / d)
                and depth < self.config.max_depth
            ]
            active_paths.add(current_str)

            parent_project = self._find_nearest_project_root(current, root_resolved, project_roots)
            markers = detect_project_markers(
                current,
                self.config.project_markers,
                allow_lightweight_heuristic=(parent_project is None),
            )
            # Prevent monorepo/Cargo internal sub-crates from polluting top-level skeleton projects
            is_project = bool(markers) and (parent_project is None or ".git" in markers)
            sample_files = collect_notable_files(current, cur_patterns, limit=16)
            file_ranks = compute_directory_file_ranks(current, sample_files)
            if file_ranks:
                # Promote high-PageRank architectural hub files ahead of flat alphabetical code files
                sample_files = sorted(
                    sample_files,
                    key=lambda fn: (
                        0 if fn.lower() in {"readme.md", "package.json", "pyproject.toml"} else 1,
                        -float(file_ranks.get(fn, 0.0)),
                        fn.lower(),
                    ),
                )
            scoped_rules = extract_scoped_rules(current)
            file_briefs = collect_file_briefs(
                current,
                sample_files,
                limit=10,
                skip_readme=is_project,
            )
            proj_summary = ""
            if is_project:
                project_roots[current_str] = current_str
                projects_detected += 1
                proj_summary = self._extract_project_summary(current, sample_files=sample_files)
            elif sample_files:
                proj_summary = self._extract_project_summary(current, sample_files=sample_files)

            inherited_project = current_str if is_project else parent_project
            dir_mtime_ns, content_fp = compute_directory_fingerprint(
                current,
                cur_patterns,
                child_dir_names=list(dirnames),
            )
            role_tag = infer_directory_role(
                current.name or current_str,
                is_project=is_project,
                depth=depth,
                sample_files=sample_files,
            )
            inode = get_dir_inode(current)
            existing = self.store.get_by_path(current_str)
            if existing is None and inode is not None:
                # Identity preservation across external offline renames using OS inode
                inode_match = self.store.get_by_inode(inode, root_str)
                if inode_match is not None and not Path(inode_match.path).exists():
                    existing = inode_match

            node = DirectoryNode(
                dir_id=existing.dir_id if existing else make_dir_id(current_str),
                path=current_str,
                name=current.name or current_str,
                parent_path=None if current == root_resolved else str(current.parent),
                root_path=root_str,
                is_project=is_project,
                project_root=inherited_project,
                project_markers=markers,
                project_summary=proj_summary,
                sample_files=sample_files,
                file_briefs=file_briefs,
                file_ranks=file_ranks,
                scoped_rules=scoped_rules,
                role_tag=role_tag,
                dir_mtime_ns=dir_mtime_ns,
                content_fingerprint=content_fp,
                depth=depth,
                inode=inode,
                exists=True,
            )
            self.store.upsert_directory(node)
            upserted.append(node)

        removed = self.store.mark_missing(root_str, active_paths)
        return upserted, removed, projects_detected

    @staticmethod
    def _extract_project_summary(project_dir: Path, *, sample_files: list[str] | None = None) -> str:
        """Read-only extraction of lightweight project/directory description from manifests, README, or file list."""
        parts: list[str] = []
        pkg_json = project_dir / "package.json"
        if pkg_json.is_file():
            try:
                data = json.loads(pkg_json.read_text(encoding="utf-8-sig", errors="replace")[:8192])
                desc = str(data.get("description") or "").strip()
                if desc:
                    parts.append(desc[:180])
            except Exception:
                pass
        pyproj = project_dir / "pyproject.toml"
        if not parts and pyproj.is_file():
            try:
                txt = pyproj.read_text(encoding="utf-8-sig", errors="replace")[:4096]
                m = re.search(r'(?m)^\s*description\s*=\s*"([^"]+)"', txt)
                if m:
                    parts.append(m.group(1).strip()[:180])
            except Exception:
                pass
        for name in ("README.md", "readme.md", "README.txt"):
            readme = project_dir / name
            if readme.is_file():
                try:
                    raw = readme.read_text(encoding="utf-8-sig", errors="replace")[:2048]
                    lines = [
                        ln.strip().lstrip("#").strip()
                        for ln in raw.splitlines()
                        if ln.strip() and not ln.strip().startswith(("![", "[![", "```", "---", "==="))
                    ]
                    snippet = " — ".join(lines[:3])[:240]
                    if snippet and snippet not in parts:
                        parts.append(snippet)
                except Exception:
                    pass
                break
        if sample_files:
            file_preview = ", ".join(sample_files[:8])
            if not parts:
                parts.append(f"包含 {len(sample_files)} 个主要文件：{file_preview}")
            elif len(parts[0]) < 160:
                parts.append(f"主要文件：{file_preview}")
        return " | ".join(parts)[:320]

    @staticmethod
    def _find_nearest_project_root(
        current: Path,
        watch_root: Path,
        known_projects: dict[str, str],
    ) -> str | None:
        probe = current
        while True:
            probe_str = str(probe)
            if probe_str in known_projects:
                return known_projects[probe_str]
            if probe == watch_root or probe.parent == probe:
                return None
            probe = probe.parent
