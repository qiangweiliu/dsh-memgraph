"""L3: DirectoryStorePort adapter backed by SQLite with inode-aware rename migration."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from dsh_memgraph.adapters.storage.sqlite_bundle import SQLiteBundle, utc_now_iso
from dsh_memgraph.domain.models import DirectoryNode
from dsh_memgraph.domain.ports import DirectoryStorePort


class SQLiteDirectoryAdapter(DirectoryStorePort):
    def __init__(self, bundle: SQLiteBundle) -> None:
        self._b = bundle

    def upsert_directory(self, node: DirectoryNode) -> None:
        now = utc_now_iso()
        node.updated_at = now
        with self._b.write_transaction() as conn:
            # Handle case where dir_id already exists under an old path (external rename via inode)
            conn.execute(
                """
                INSERT INTO directories (
                    dir_id, path, name, parent_path, root_path,
                    is_project, project_root, project_markers_json,
                    project_summary, sample_files_json, file_briefs_json,
                    file_ranks_json, scoped_rules_json,
                    role_tag, dir_mtime_ns, content_fingerprint,
                    depth, inode, exists_flag, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(dir_id) DO UPDATE SET
                    path = excluded.path,
                    name = excluded.name,
                    parent_path = excluded.parent_path,
                    root_path = excluded.root_path,
                    is_project = excluded.is_project,
                    project_root = excluded.project_root,
                    project_markers_json = excluded.project_markers_json,
                    project_summary = excluded.project_summary,
                    sample_files_json = excluded.sample_files_json,
                    file_briefs_json = excluded.file_briefs_json,
                    file_ranks_json = excluded.file_ranks_json,
                    scoped_rules_json = excluded.scoped_rules_json,
                    role_tag = excluded.role_tag,
                    dir_mtime_ns = excluded.dir_mtime_ns,
                    content_fingerprint = excluded.content_fingerprint,
                    depth = excluded.depth,
                    inode = excluded.inode,
                    exists_flag = excluded.exists_flag,
                    updated_at = excluded.updated_at
                """,
                (
                    node.dir_id,
                    node.path,
                    node.name,
                    node.parent_path,
                    node.root_path,
                    1 if node.is_project else 0,
                    node.project_root,
                    json.dumps(node.project_markers, ensure_ascii=False),
                    node.project_summary or "",
                    json.dumps(node.sample_files or [], ensure_ascii=False),
                    json.dumps(node.file_briefs or {}, ensure_ascii=False),
                    json.dumps(node.file_ranks or {}, ensure_ascii=False),
                    json.dumps(node.scoped_rules or [], ensure_ascii=False),
                    node.role_tag or "",
                    int(node.dir_mtime_ns or 0),
                    node.content_fingerprint or "",
                    node.depth,
                    node.inode,
                    1 if node.exists else 0,
                    now,
                ),
            )

    def mark_missing(self, root_path: str, active_paths: set[str]) -> list[DirectoryNode]:
        now = utc_now_iso()
        removed: list[DirectoryNode] = []
        with self._b.write_transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM directories WHERE root_path = ? AND exists_flag = 1",
                (root_path,),
            ).fetchall()
            for r in rows:
                if r["path"] not in active_paths:
                    self._b.conn.execute(
                        "UPDATE directories SET exists_flag = 0, updated_at = ? WHERE dir_id = ?",
                        (now, r["dir_id"]),
                    )
                    entry = self._row_to_dir(r)
                    entry.exists = False
                    entry.updated_at = now
                    removed.append(entry)
        return removed

    def rename_directory(self, old_path: str, new_path: str) -> list[tuple[str, str, str]]:
        now = utc_now_iso()
        migrated: list[tuple[str, str, str]] = []
        with self._b.write_transaction() as conn:
            rows = conn.execute("SELECT * FROM directories WHERE exists_flag = 1").fetchall()
            for r in rows:
                cur = r["path"]
                if cur == old_path or cur.startswith(old_path + "/") or cur.startswith(old_path + "\\"):
                    suffix = cur[len(old_path) :]
                    updated_path = new_path + suffix
                    updated_name = Path(updated_path).name or updated_path
                    updated_parent = str(Path(updated_path).parent) if r["parent_path"] else None
                    updated_proj_root = r["project_root"]
                    if updated_proj_root and (
                        updated_proj_root == old_path
                        or updated_proj_root.startswith(old_path + "/")
                        or updated_proj_root.startswith(old_path + "\\")
                    ):
                        updated_proj_root = new_path + updated_proj_root[len(old_path) :]
                    self._b.conn.execute(
                        """
                        UPDATE directories
                        SET path = ?, name = ?, parent_path = ?, project_root = ?, updated_at = ?
                        WHERE dir_id = ?
                        """,
                        (updated_path, updated_name, updated_parent, updated_proj_root, now, r["dir_id"]),
                    )
                    migrated.append((r["dir_id"], cur, updated_path))
        return migrated

    def get_by_path(self, path: str) -> DirectoryNode | None:
        with self._b.lock:
            row = self._b.conn.execute("SELECT * FROM directories WHERE path = ?", (path,)).fetchone()
            return self._row_to_dir(row) if row else None

    def get_by_inode(self, inode: str, root_path: str) -> DirectoryNode | None:
        with self._b.lock:
            row = self._b.conn.execute(
                "SELECT * FROM directories WHERE inode = ? AND root_path = ? ORDER BY updated_at DESC LIMIT 1",
                (inode, root_path),
            ).fetchone()
            return self._row_to_dir(row) if row else None

    def list_directories(self, only_existing: bool = True) -> list[DirectoryNode]:
        with self._b.lock:
            if only_existing:
                rows = self._b.conn.execute(
                    "SELECT * FROM directories WHERE exists_flag = 1 ORDER BY depth ASC, path ASC"
                ).fetchall()
            else:
                rows = self._b.conn.execute(
                    "SELECT * FROM directories ORDER BY depth ASC, path ASC"
                ).fetchall()
            return [self._row_to_dir(r) for r in rows]

    @staticmethod
    def _row_to_dir(row: sqlite3.Row) -> DirectoryNode:
        keys = set(row.keys())
        raw_samples = row["sample_files_json"] if "sample_files_json" in keys else "[]"
        try:
            sample_files = [str(x) for x in json.loads(raw_samples or "[]")]
        except Exception:
            sample_files = []
        raw_briefs = row["file_briefs_json"] if "file_briefs_json" in keys else "{}"
        try:
            parsed_briefs = json.loads(raw_briefs or "{}")
            file_briefs = {str(k): str(v) for k, v in parsed_briefs.items()} if isinstance(parsed_briefs, dict) else {}
        except Exception:
            file_briefs = {}
        raw_ranks = row["file_ranks_json"] if "file_ranks_json" in keys else "{}"
        try:
            parsed_ranks = json.loads(raw_ranks or "{}")
            file_ranks = {str(k): float(v) for k, v in parsed_ranks.items()} if isinstance(parsed_ranks, dict) else {}
        except Exception:
            file_ranks = {}
        raw_rules = row["scoped_rules_json"] if "scoped_rules_json" in keys else "[]"
        try:
            scoped_rules = [str(x) for x in json.loads(raw_rules or "[]")]
        except Exception:
            scoped_rules = []
        return DirectoryNode(
            dir_id=row["dir_id"],
            path=row["path"],
            name=row["name"],
            parent_path=row["parent_path"],
            root_path=row["root_path"],
            is_project=bool(row["is_project"]),
            project_root=row["project_root"],
            project_markers=json.loads(row["project_markers_json"]),
            project_summary=str(row["project_summary"] or "") if "project_summary" in keys else "",
            sample_files=sample_files,
            file_briefs=file_briefs,
            file_ranks=file_ranks,
            scoped_rules=scoped_rules,
            role_tag=str(row["role_tag"] or "") if "role_tag" in keys else "",
            dir_mtime_ns=int(row["dir_mtime_ns"] or 0) if "dir_mtime_ns" in keys else 0,
            content_fingerprint=str(row["content_fingerprint"] or "") if "content_fingerprint" in keys else "",
            depth=int(row["depth"]),
            inode=row["inode"],
            exists=bool(row["exists_flag"]),
            updated_at=row["updated_at"],
        )
