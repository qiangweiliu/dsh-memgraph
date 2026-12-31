"""L3: Shared thread-safe SQLite connection manager with WAL + busy_timeout + BEGIN IMMEDIATE."""

from __future__ import annotations

import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

logger = logging.getLogger("dsh_memgraph.sqlite")

SCHEMA_VERSION = 3


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SQLiteBundle:
    """Owns the SQLite connection with multi-process safe WAL, busy_timeout, and BEGIN IMMEDIATE."""

    def __init__(self, db_path: str | Path, busy_timeout_ms: int = 15000) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._tx_depth = 0
        # Delegate lock waiting to SQLite's native busy_timeout and manage transactions explicitly
        self.conn = sqlite3.connect(
            str(self.db_path),
            timeout=0.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)};")
        self.conn.execute("PRAGMA journal_mode = WAL;")
        self.conn.execute("PRAGMA synchronous = NORMAL;")
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.fts5_enabled = False
        self._init_schema()

    @contextmanager
    def read_connection(self) -> Iterator[sqlite3.Connection]:
        """Acquire RLock around read operations sharing the single SQLite connection."""
        with self.lock:
            yield self.conn

    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        """Acquire RLock and an explicit SQLite BEGIN IMMEDIATE write transaction (re-entrant)."""
        with self.lock:
            is_outer = self._tx_depth == 0
            if is_outer:
                self.conn.execute("BEGIN IMMEDIATE")
            self._tx_depth += 1
            try:
                yield self.conn
            except Exception:
                self._tx_depth -= 1
                if is_outer:
                    try:
                        self.conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                raise
            else:
                self._tx_depth -= 1
                if is_outer:
                    self.conn.execute("COMMIT")

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    def _init_schema(self) -> None:
        with self.write_transaction() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ingestion_watermarks (
                    source_path TEXT PRIMARY KEY,
                    file_mtime REAL NOT NULL,
                    file_size INTEGER NOT NULL,
                    last_line INTEGER NOT NULL DEFAULT 0,
                    content_hash TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS day_summaries (
                    day TEXT PRIMARY KEY,
                    overview TEXT NOT NULL,
                    source_files_json TEXT NOT NULL,
                    record_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'active',
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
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
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_events_day ON memory_events(day);")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    description TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                );
                """
            )
            applied = {
                int(r["version"])
                for r in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
            if 1 not in applied:
                conn.execute(
                    "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?, ?, ?)",
                    (1, "base hexagonal bi-temporal schema", utc_now_iso()),
                )
            if 2 not in applied:
                existing_cols = {
                    str(r["name"])
                    for r in conn.execute("PRAGMA table_info(memory_events)").fetchall()
                }
                for col_name, col_ddl in (
                    ("event_kind", "ALTER TABLE memory_events ADD COLUMN event_kind TEXT NOT NULL DEFAULT 'task'"),
                    ("source_origin", "ALTER TABLE memory_events ADD COLUMN source_origin TEXT NOT NULL DEFAULT 'user_fact'"),
                    ("source_turns", "ALTER TABLE memory_events ADD COLUMN source_turns INTEGER NOT NULL DEFAULT 1"),
                    ("confidence", "ALTER TABLE memory_events ADD COLUMN confidence REAL NOT NULL DEFAULT 0.8"),
                    ("pitfalls_json", "ALTER TABLE memory_events ADD COLUMN pitfalls_json TEXT NOT NULL DEFAULT '[]'"),
                    ("process_steps_json", "ALTER TABLE memory_events ADD COLUMN process_steps_json TEXT NOT NULL DEFAULT '[]'"),
                ):
                    if col_name not in existing_cols:
                        conn.execute(col_ddl)
                conn.execute(
                    "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?, ?, ?)",
                    (2, "event quality, source_origin, pitfalls and process_steps columns", utc_now_iso()),
                )
            # Physically isolated recall audit log (tracks what the user reviewed without polluting memory_events)
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS recall_audit (
                    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    session_id TEXT,
                    query TEXT NOT NULL,
                    strategy TEXT NOT NULL,
                    detected_days_json TEXT NOT NULL DEFAULT '[]',
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    top_event_ids_json TEXT NOT NULL DEFAULT '[]'
                );
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_recall_audit_ts ON recall_audit(timestamp DESC);")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS directories (
                    dir_id TEXT PRIMARY KEY,
                    path TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    parent_path TEXT,
                    root_path TEXT NOT NULL,
                    is_project INTEGER NOT NULL DEFAULT 0,
                    project_root TEXT,
                    project_markers_json TEXT NOT NULL,
                    project_summary TEXT NOT NULL DEFAULT '',
                    sample_files_json TEXT NOT NULL DEFAULT '[]',
                    file_briefs_json TEXT NOT NULL DEFAULT '{}',
                    file_ranks_json TEXT NOT NULL DEFAULT '{}',
                    scoped_rules_json TEXT NOT NULL DEFAULT '[]',
                    role_tag TEXT NOT NULL DEFAULT '',
                    dir_mtime_ns INTEGER NOT NULL DEFAULT 0,
                    content_fingerprint TEXT NOT NULL DEFAULT '',
                    depth INTEGER NOT NULL DEFAULT 0,
                    inode TEXT,
                    exists_flag INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                );
                """
            )
            for dir_col_ddl in (
                "ALTER TABLE directories ADD COLUMN project_summary TEXT NOT NULL DEFAULT ''",
                "ALTER TABLE directories ADD COLUMN sample_files_json TEXT NOT NULL DEFAULT '[]'",
                "ALTER TABLE directories ADD COLUMN file_briefs_json TEXT NOT NULL DEFAULT '{}'",
                "ALTER TABLE directories ADD COLUMN file_ranks_json TEXT NOT NULL DEFAULT '{}'",
                "ALTER TABLE directories ADD COLUMN scoped_rules_json TEXT NOT NULL DEFAULT '[]'",
                "ALTER TABLE directories ADD COLUMN role_tag TEXT NOT NULL DEFAULT ''",
                "ALTER TABLE directories ADD COLUMN dir_mtime_ns INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE directories ADD COLUMN content_fingerprint TEXT NOT NULL DEFAULT ''",
            ):
                try:
                    conn.execute(dir_col_ddl)
                except sqlite3.OperationalError:
                    pass
            conn.execute("CREATE INDEX IF NOT EXISTS idx_dir_root ON directories(root_path);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_dir_inode ON directories(inode, root_path);")
            conn.execute(
                """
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
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_nodes_type ON graph_nodes(node_type);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_nodes_scope ON graph_nodes(scope);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_nodes_project ON graph_nodes(project_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_nodes_day ON graph_nodes(day);")
            conn.execute(
                """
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
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_edges_source ON graph_edges(source_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_edges_target ON graph_edges(target_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_edges_type ON graph_edges(edge_type);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_edges_valid ON graph_edges(invalid_at, archived);")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS communities (
                    community_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    member_node_ids_json TEXT NOT NULL,
                    project_ids_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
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
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sdocs_project ON search_docs(project_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sdocs_day ON search_docs(day);")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS search_vectors (
                    node_id TEXT PRIMARY KEY,
                    embedding_json TEXT NOT NULL DEFAULT '',
                    embedding_blob BLOB,
                    quant_scale REAL NOT NULL DEFAULT 1.0,
                    dim INTEGER NOT NULL DEFAULT 0,
                    norm REAL NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (node_id) REFERENCES search_docs(node_id) ON DELETE CASCADE
                );
                """
            )
            # Event-Sourced append-only local-first projection log
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_event_log (
                    seq_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    op_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}'
                );
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_evlog_ts ON memory_event_log(ts DESC);")
            if 3 not in applied:
                ev_cols = {
                    str(r["name"])
                    for r in conn.execute("PRAGMA table_info(memory_events)").fetchall()
                }
                for col_name, col_ddl in (
                    ("memory_layer", "ALTER TABLE memory_events ADD COLUMN memory_layer TEXT NOT NULL DEFAULT 'episodic'"),
                    ("mem_cube_scope", "ALTER TABLE memory_events ADD COLUMN mem_cube_scope TEXT NOT NULL DEFAULT 'global'"),
                    ("support_count", "ALTER TABLE memory_events ADD COLUMN support_count INTEGER NOT NULL DEFAULT 1"),
                    ("contradict_count", "ALTER TABLE memory_events ADD COLUMN contradict_count INTEGER NOT NULL DEFAULT 0"),
                    ("foresight_json", "ALTER TABLE memory_events ADD COLUMN foresight_json TEXT NOT NULL DEFAULT '[]'"),
                ):
                    if col_name not in ev_cols:
                        conn.execute(col_ddl)
                edge_cols = {
                    str(r["name"])
                    for r in conn.execute("PRAGMA table_info(graph_edges)").fetchall()
                }
                for col_name, col_ddl in (
                    ("graph_view", "ALTER TABLE graph_edges ADD COLUMN graph_view TEXT NOT NULL DEFAULT 'semantic'"),
                    ("support_count", "ALTER TABLE graph_edges ADD COLUMN support_count INTEGER NOT NULL DEFAULT 1"),
                ):
                    if col_name not in edge_cols:
                        conn.execute(col_ddl)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_edges_view ON graph_edges(graph_view);")
                vec_cols = {
                    str(r["name"])
                    for r in conn.execute("PRAGMA table_info(search_vectors)").fetchall()
                }
                for col_name, col_ddl in (
                    ("embedding_blob", "ALTER TABLE search_vectors ADD COLUMN embedding_blob BLOB"),
                    ("quant_scale", "ALTER TABLE search_vectors ADD COLUMN quant_scale REAL NOT NULL DEFAULT 1.0"),
                    ("dim", "ALTER TABLE search_vectors ADD COLUMN dim INTEGER NOT NULL DEFAULT 0"),
                ):
                    if col_name not in vec_cols:
                        conn.execute(col_ddl)
                conn.execute(
                    "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?, ?, ?)",
                    (
                        3,
                        "v3 cognitive taxonomy, MAGMA graph_view, Int8 BLOB vectors, Repo Map ranks, scoped rules, event log",
                        utc_now_iso(),
                    ),
                )
            try:
                conn.execute(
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
