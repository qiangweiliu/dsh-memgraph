"""Tests for L0 domain invariants and L1A/L1B ingestion (summarization + directory coalescing)."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from dsh_memgraph import DirectoryConfig, DshMemGraphPlugin, MemGraphConfig
from dsh_memgraph.domain.events import DirectoryChangeKind, DirectoryDeltaItem
from dsh_memgraph.domain.exceptions import IsolationError, ProvenanceError
from dsh_memgraph.domain.models import MemoryEvent, ProvenancePointer
from dsh_memgraph.ingestion.directory.coalescer import DirectoryEventCoalescer
from dsh_memgraph.ingestion.summarization.provenance import ensure_provenance


class TestL0AndL1Ingestion(unittest.TestCase):
    def test_isolation_and_provenance_invariants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "raw"
            raw.mkdir()
            with self.assertRaises(IsolationError):
                MemGraphConfig(raw_memory_dir=str(raw), plugin_data_dir=str(raw / "derived")).validate_isolation()
            with self.assertRaises(IsolationError):
                MemGraphConfig(raw_memory_dir=str(raw / "nested"), plugin_data_dir=str(raw)).validate_isolation()

        with self.assertRaises(ProvenanceError):
            ProvenancePointer(source_path="", start_line=1)
        with self.assertRaises(ProvenanceError):
            ProvenancePointer(source_path="/tmp/a.jsonl")
        with self.assertRaises(ProvenanceError):
            ensure_provenance(
                MemoryEvent(
                    event_id="evt:1",
                    day="2026-12-26",
                    title="no provenance",
                    summary="missing",
                    occurred_at="2026-12-26T10:00:00",
                    provenance=[],
                )
            )

    def test_coalescer_cancels_burst_and_pairs_rename(self) -> None:
        items = [
            DirectoryDeltaItem(DirectoryChangeKind.CREATED, "/ws/tmp_dir", "/ws"),
            DirectoryDeltaItem(DirectoryChangeKind.DELETED, "/ws/tmp_dir", "/ws"),
            DirectoryDeltaItem(DirectoryChangeKind.DELETED, "/ws/proj/old_mod", "/ws"),
            DirectoryDeltaItem(DirectoryChangeKind.CREATED, "/ws/proj/new_mod", "/ws"),
        ]
        coalesced = DirectoryEventCoalescer.coalesce(items)
        self.assertEqual(len(coalesced), 1)
        self.assertEqual(coalesced[0].kind, DirectoryChangeKind.MOVED)
        self.assertEqual(coalesced[0].path, "/ws/proj/old_mod")
        self.assertEqual(coalesced[0].dest_path, "/ws/proj/new_mod")

    def test_gitignore_filtering_watermark_and_live_watcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            proj = ws / "alpha-api"
            (proj / "src").mkdir(parents=True)
            (proj / "ignored_custom").mkdir(parents=True)
            (proj / "pyproject.toml").write_text("[project]\nname='alpha-api'\n", encoding="utf-8")
            (proj / ".gitignore").write_text("ignored_custom/\n", encoding="utf-8")

            raw = root / "raw"
            raw.mkdir()
            raw_file = raw / "2026-12-26.jsonl"
            raw_file.write_text(
                json.dumps(
                    {
                        "id": "r1",
                        "timestamp": "2026-12-26T10:00:00",
                        "cwd": str((proj / "src").resolve()),
                        "content": "决定 alpha-api 缓存采用 Redis 集群支撑登录态。",
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            orig = raw_file.read_text(encoding="utf-8")

            cfg = MemGraphConfig(
                raw_memory_dir=str(raw),
                plugin_data_dir=str(root / "derived"),
                directory=DirectoryConfig(
                    watch_roots=[str(ws)],
                    prefer_watchdog=False,
                    poll_interval_seconds=0.12,
                    debounce_ms=80,
                ),
            )
            with DshMemGraphPlugin(cfg) as plugin:
                r1 = plugin.sync()
                self.assertEqual(r1["directory"]["projects_detected"], 1)
                self.assertEqual(r1["summarization"]["sources_changed"], 1)
                self.assertEqual(raw_file.read_text(encoding="utf-8"), orig)

                # .gitignore directory must not be indexed
                tracked_paths = {d.path for d in plugin.container.directory_store.list_directories()}
                self.assertFalse(any("ignored_custom" in p for p in tracked_paths))

                # Watermark skips unchanged source
                r2 = plugin.sync()
                self.assertEqual(r2["summarization"]["sources_changed"], 0)

                # Real-time polling watcher -> coalescer -> EventBus -> L2A graph update
                backend = plugin.start_watching()
                self.assertEqual(backend, "polling")
                live_dir = proj / "src" / "live_mod"
                live_dir.mkdir()
                deadline = time.time() + 3.0
                found_node = None
                while time.time() < deadline:
                    d_entry = plugin.container.directory_store.get_by_path(str(live_dir.resolve()))
                    if d_entry is not None:
                        found_node = plugin.container.graph_store.get_node(d_entry.dir_id)
                        if found_node is not None:
                            break
                    time.sleep(0.05)
                self.assertIsNotNone(found_node, "Live created directory should propagate to L2 graph via EventBus")


if __name__ == "__main__":
    unittest.main()
