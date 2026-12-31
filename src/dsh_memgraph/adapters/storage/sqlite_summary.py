"""L3: SummaryStorePort adapter backed by SQLite."""

from __future__ import annotations

import json
import sqlite3

from dsh_memgraph.adapters.storage.sqlite_bundle import SQLiteBundle, utc_now_iso
from dsh_memgraph.domain.models import (
    DayStatus,
    DaySummary,
    FactClaim,
    MemoryEvent,
    ProvenancePointer,
    WatermarkRecord,
)
from dsh_memgraph.domain.ports import SummaryStorePort


class SQLiteSummaryAdapter(SummaryStorePort):
    def __init__(self, bundle: SQLiteBundle) -> None:
        self._b = bundle

    def get_watermark(self, source_path: str) -> WatermarkRecord | None:
        with self._b.lock:
            row = self._b.conn.execute(
                "SELECT * FROM ingestion_watermarks WHERE source_path = ?",
                (source_path,),
            ).fetchone()
            if not row:
                return None
            return WatermarkRecord(
                source_path=row["source_path"],
                file_mtime=float(row["file_mtime"]),
                file_size=int(row["file_size"]),
                last_line=int(row["last_line"]),
                content_hash=row["content_hash"],
                updated_at=row["updated_at"],
            )

    def upsert_watermark(self, record: WatermarkRecord) -> None:
        with self._b.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO ingestion_watermarks (source_path, file_mtime, file_size, last_line, content_hash, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_path) DO UPDATE SET
                    file_mtime = excluded.file_mtime,
                    file_size = excluded.file_size,
                    last_line = excluded.last_line,
                    content_hash = excluded.content_hash,
                    updated_at = excluded.updated_at
                """,
                (
                    record.source_path,
                    record.file_mtime,
                    record.file_size,
                    record.last_line,
                    record.content_hash,
                    utc_now_iso(),
                ),
            )

    def save_day_summary(self, summary: DaySummary) -> None:
        now = utc_now_iso()
        summary.updated_at = summary.updated_at or now
        with self._b.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO day_summaries (day, overview, source_files_json, record_count, status, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(day) DO UPDATE SET
                    overview = excluded.overview,
                    source_files_json = excluded.source_files_json,
                    record_count = excluded.record_count,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (
                    summary.day,
                    summary.overview,
                    json.dumps(sorted(set(summary.source_files)), ensure_ascii=False),
                    summary.record_count,
                    summary.status.value,
                    summary.updated_at,
                ),
            )
            self._b.conn.execute("DELETE FROM memory_events WHERE day = ?", (summary.day,))
            for ev in summary.events:
                ev.created_at = ev.created_at or now
                ev.updated_at = now
                self._b.conn.execute(
                    """
                    INSERT INTO memory_events (
                        event_id, day, title, summary, occurred_at, importance,
                        event_kind, memory_layer, source_origin, mem_cube_scope,
                        source_turns, confidence, support_count, contradict_count,
                        decisions_json, pitfalls_json, process_steps_json, foresight_json,
                        fact_claims_json, entities_json, related_paths_json,
                        provenance_json, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ev.event_id,
                        ev.day,
                        ev.title,
                        ev.summary,
                        ev.occurred_at,
                        ev.importance,
                        ev.event_kind,
                        ev.memory_layer,
                        ev.source_origin,
                        ev.mem_cube_scope,
                        ev.source_turns,
                        ev.confidence,
                        ev.support_count,
                        ev.contradict_count,
                        json.dumps(ev.decisions, ensure_ascii=False),
                        json.dumps(ev.pitfalls, ensure_ascii=False),
                        json.dumps(ev.process_steps, ensure_ascii=False),
                        json.dumps(ev.foresight_items, ensure_ascii=False),
                        json.dumps([c.to_dict() for c in ev.fact_claims], ensure_ascii=False),
                        json.dumps(ev.entities, ensure_ascii=False),
                        json.dumps(ev.related_paths, ensure_ascii=False),
                        json.dumps([p.to_dict() for p in ev.provenance], ensure_ascii=False),
                        ev.created_at,
                        ev.updated_at,
                    ),
                )

    def get_day_summary(self, day: str) -> DaySummary | None:
        with self._b.lock:
            row = self._b.conn.execute("SELECT * FROM day_summaries WHERE day = ?", (day,)).fetchone()
            if not row:
                return None
            return DaySummary(
                day=row["day"],
                overview=row["overview"],
                events=self.list_events(day=day),
                source_files=json.loads(row["source_files_json"]),
                record_count=int(row["record_count"]),
                status=DayStatus(row["status"]),
                updated_at=row["updated_at"],
            )

    def list_day_summaries(self) -> list[DaySummary]:
        with self._b.lock:
            rows = self._b.conn.execute("SELECT day FROM day_summaries ORDER BY day DESC").fetchall()
            out: list[DaySummary] = []
            for r in rows:
                ds = self.get_day_summary(r["day"])
                if ds is not None:
                    out.append(ds)
            return out

    def get_event(self, event_id: str) -> MemoryEvent | None:
        with self._b.lock:
            row = self._b.conn.execute("SELECT * FROM memory_events WHERE event_id = ?", (event_id,)).fetchone()
            return self._row_to_event(row) if row else None

    def list_events(self, day: str | None = None) -> list[MemoryEvent]:
        with self._b.lock:
            if day:
                rows = self._b.conn.execute(
                    "SELECT * FROM memory_events WHERE day = ? ORDER BY importance DESC, event_id ASC",
                    (day,),
                ).fetchall()
            else:
                rows = self._b.conn.execute(
                    "SELECT * FROM memory_events ORDER BY day DESC, importance DESC"
                ).fetchall()
            return [self._row_to_event(r) for r in rows]

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> MemoryEvent:
        keys = set(row.keys())
        return MemoryEvent(
            event_id=row["event_id"],
            day=row["day"],
            title=row["title"],
            summary=row["summary"],
            occurred_at=row["occurred_at"],
            importance=float(row["importance"]),
            event_kind=str(row["event_kind"]) if "event_kind" in keys else "task",
            memory_layer=str(row["memory_layer"]) if "memory_layer" in keys else "episodic",
            source_origin=str(row["source_origin"]) if "source_origin" in keys else "user_fact",
            mem_cube_scope=str(row["mem_cube_scope"]) if "mem_cube_scope" in keys else "global",
            source_turns=int(row["source_turns"]) if "source_turns" in keys else 1,
            confidence=float(row["confidence"]) if "confidence" in keys else 0.8,
            support_count=int(row["support_count"]) if "support_count" in keys else 1,
            contradict_count=int(row["contradict_count"]) if "contradict_count" in keys else 0,
            decisions=json.loads(row["decisions_json"]),
            pitfalls=json.loads(row["pitfalls_json"]) if "pitfalls_json" in keys else [],
            process_steps=json.loads(row["process_steps_json"]) if "process_steps_json" in keys else [],
            foresight_items=json.loads(row["foresight_json"]) if "foresight_json" in keys else [],
            fact_claims=[FactClaim.from_dict(c) for c in json.loads(row["fact_claims_json"])],
            entities=json.loads(row["entities_json"]),
            related_paths=json.loads(row["related_paths_json"]),
            provenance=[ProvenancePointer.from_dict(p) for p in json.loads(row["provenance_json"])],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def record_recall_audit(self, entry: dict) -> None:
        now = str(entry.get("timestamp") or utc_now_iso())
        with self._b.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO recall_audit (
                    timestamp, session_id, query, strategy,
                    detected_days_json, hit_count, top_event_ids_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    entry.get("session_id"),
                    str(entry.get("query") or "")[:300],
                    str(entry.get("strategy") or "global"),
                    json.dumps(list(entry.get("detected_days") or []), ensure_ascii=False),
                    int(entry.get("hit_count", 0)),
                    json.dumps(list(entry.get("top_event_ids") or [])[:8], ensure_ascii=False),
                ),
            )
            # Keep bounded ring buffer of latest 200 audit rows
            conn.execute(
                """
                DELETE FROM recall_audit
                WHERE audit_id NOT IN (
                    SELECT audit_id FROM recall_audit ORDER BY audit_id DESC LIMIT 200
                )
                """
            )

    def list_recall_audit(self, limit: int = 30) -> list[dict]:
        lim = max(1, min(200, int(limit)))
        with self._b.lock:
            rows = self._b.conn.execute(
                "SELECT * FROM recall_audit ORDER BY audit_id DESC LIMIT ?",
                (lim,),
            ).fetchall()
            return [
                {
                    "audit_id": int(r["audit_id"]),
                    "timestamp": r["timestamp"],
                    "session_id": r["session_id"],
                    "query": r["query"],
                    "strategy": r["strategy"],
                    "detected_days": json.loads(r["detected_days_json"]),
                    "hit_count": int(r["hit_count"]),
                    "top_event_ids": json.loads(r["top_event_ids_json"]),
                }
                for r in rows
            ]
