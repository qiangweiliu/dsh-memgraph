"""L3: Shared thread-safe SQLite connection manager & v2 schema (WAL + bi-temporal + FTS5 + vectors)."""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SQLiteBundle:
    """Owns the shared SQLite connection and initializes all v2 tables & indices."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA foreign_keys=ON;")
        self.fts5_enabled = False
        self._init_schema()

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    def _init_schema(self) -> None:
        with self.lock, self.conn:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS ingestion_watermarks (
                    source_path TEXT PRIMARY KEY,
                    file_mtime REAL NOT NULL,
                    file_size INTEGER NOT NULL,
                    last_line INTEGER NOT NULL DEFAULT 0,
                    content_hash TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS day_summaries (
                    day TEXT PRIMARY KEY,
                    overview TEXT NOT NULL,
                    source_files_json TEXT NOT NULL,
                    record_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'active',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS memory_events (
                    event_id TEXT PRIMARY KEY,
                    day TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    importance REAL NOT NULL DEFAULT 0.7,
                    decisions_json TEXT NOT NULL,
                    fact_claims_json TEXT NOT NULL,
                    entities_json TEXT NOT NULL,
                    related_paths_json TEXT NOT NULL,
                    provenance_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (day) REFERENCES day_summaries(day) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_events_day ON memory_events(day);

                CREATE TABLE IF NOT EXISTS directories (
                    dir_id TEXT PRIMARY KEY,
                    path TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    parent_path TEXT,
                    root_path TEXT NOT NULL,
                    is_project INTEGER NOT NULL DEFAULT 0,
                    project_root TEXT,
                    project_markers_json TEXT NOT NULL,
                    depth INTEGER NOT NULL DEFAULT 0,
                    inode TEXT,
                    exists_flag INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_dir_root ON directories(root_path);
                CREATE INDEX IF NOT EXISTS idx_dir_inode ON directories(inode, root_path);

                CREATE TABLE IF NOT EXISTS graph_nodes (
                    node_id TEXT PRIMARY KEY,
                    node_type TEXT NOT NULL,
                    label TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT 'global',
                    project_id TEXT,
                    day TEXT,
                    aliases_json TEXT NOT NULL DEFAULT '[]',
                    properties_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_nodes_type ON graph_nodes(node_type);
                CREATE INDEX IF NOT EXISTS idx_nodes_scope ON graph_nodes(scope);
                CREATE INDEX IF NOT EXISTS idx_nodes_project ON graph_nodes(project_id);
                CREATE INDEX IF NOT EXISTS idx_nodes_day ON graph_nodes(day);

                CREATE TABLE IF NOT EXISTS graph_edges (
                    edge_id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    edge_type TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT 'global',
                    weight REAL NOT NULL DEFAULT 1.0,
                    valid_at TEXT,
                    invalid_at TEXT,
                    created_at TEXT NOT NULL,
                    expired_at TEXT,
                    supersedes_edge_id TEXT,
                    archived INTEGER NOT NULL DEFAULT 0,
                    properties_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (source_id) REFERENCES graph_nodes(node_id) ON DELETE CASCADE,
                    FOREIGN KEY (target_id) REFERENCES graph_nodes(node_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_edges_source ON graph_edges(source_id);
                CREATE INDEX IF NOT EXISTS idx_edges_target ON graph_edges(target_id);
                CREATE INDEX IF NOT EXISTS idx_edges_type ON graph_edges(edge_type);
                CREATE INDEX IF NOT EXISTS idx_edges_valid ON graph_edges(invalid_at, archived);

                CREATE TABLE IF NOT EXISTS communities (
                    community_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    member_node_ids_json TEXT NOT NULL,
                    project_ids_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS search_docs (
                    node_id TEXT PRIMARY KEY,
                    node_type TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    project_id TEXT,
                    day TEXT,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    tokens_text TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_sdocs_project ON search_docs(project_id);
                CREATE INDEX IF NOT EXISTS idx_sdocs_day ON search_docs(day);

                CREATE TABLE IF NOT EXISTS search_vectors (
                    node_id TEXT PRIMARY KEY,
                    embedding_json TEXT NOT NULL,
                    norm REAL NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (node_id) REFERENCES search_docs(node_id) ON DELETE CASCADE
                );
                """
            )
            try:
                self.conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
                        node_id UNINDEXED,
                        tokens_text
                    );
                    """
                )
                self.fts5_enabled = True
            except sqlite3.OperationalError:
                self.fts5_enabled = False
