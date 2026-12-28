"""Tests for L1A Write Gate (anti-pollution, meta-query exclusion, dedup) & L4 strict temporal filtering."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from dsh_memgraph import DirectoryConfig, DshMemGraphPlugin, MemGraphConfig
from dsh_memgraph.retrieval.grounding import extract_target_days


class TestMemoryQualityAndTemporalFilter(unittest.TestCase):
    def test_write_gate_blocks_smoke_tests_scaffolds_meta_queries_and_self_echo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            proj = ws / "demo-app"
            proj.mkdir(parents=True)
            (proj / "pyproject.toml").write_text("[project]\nname='demo-app'\n", encoding="utf-8")

            raw = root / "raw"
            raw.mkdir()
            records = [
                # 1. Smoke test session -> MUST be rejected
                {
                    "id": "smoke-1",
                    "timestamp": "2026-12-28T09:00:00",
                    "session_id": "sess-smoke",
                    "role": "user",
                    "content": "tst",
                },
                {
                    "id": "smoke-2",
                    "timestamp": "2026-12-28T09:00:05",
                    "session_id": "sess-smoke",
                    "role": "assistant",
                    "content": "一切正常，随时可以开始。",
                },
                # 2. Pure meta-memory query + self-echo table referencing 2026-11-13 -> MUST be rejected
                {
                    "id": "meta-1",
                    "timestamp": "2026-12-28T10:00:00",
                    "session_id": "sess-meta",
                    "role": "user",
                    "content": "dsh在当前pc上完成了那些任务",
                },
                {
                    "id": "meta-2",
                    "timestamp": "2026-12-28T10:00:05",
                    "session_id": "sess-meta",
                    "role": "assistant",
                    "content": "根据本机 DSH 会话历史记忆图谱：\n| 2026-11-13 | 分析 DSH 提示词问题 |",
                },
                # 3. Scaffold-only checkpoint -> MUST be rejected
                {
                    "id": "ckpt-1",
                    "timestamp": "2026-12-28T11:00:00",
                    "session_id": "sess-ckpt",
                    "role": "summary",
                    "content": "## Context Checkpoint\n## Primary Request and Intent",
                },
                # 4. Real substantive engineering task -> MUST be admitted cleanly
                {
                    "id": "real-1",
                    "timestamp": "2026-12-28T14:00:00",
                    "session_id": "sess-real",
                    "role": "user",
                    "cwd": str(proj),
                    "content": "修复 demo-app 缓存雪崩问题，决定将 Redis 切换为 Valkey 并增加互斥锁。",
                },
            ]
            (raw / "2026-12-28.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
                encoding="utf-8",
            )

            cfg = MemGraphConfig(
                raw_memory_dir=str(raw),
                plugin_data_dir=str(root / "derived"),
                directory=DirectoryConfig(watch_roots=[str(ws)]),
            )
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                day = plugin.get_day("2026-12-28")
                assert day is not None
                self.assertEqual(len(day.events), 1, f"Expected only 1 real task, got {[e.title for e in day.events]}")
                ev = day.events[0]
                self.assertIn("缓存雪崩", ev.title)
                self.assertEqual(ev.event_kind, "decision")
                self.assertGreaterEqual(ev.confidence, 0.7)
                self.assertEqual(ev.source_turns, 1)

    def test_intraday_deduplication_merges_redundant_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            records = [
                {
                    "id": "r1",
                    "timestamp": "2026-12-28T10:00:00",
                    "session_id": "s1",
                    "role": "user",
                    "content": "完成单片机链接脚本分析与内存段布局优化方案。",
                },
                {
                    "id": "r2",
                    "timestamp": "2026-12-28T11:00:00",
                    "session_id": "s2",
                    "role": "user",
                    "content": "完成单片机链接脚本分析与内存段布局优化方案！",
                },
            ]
            (raw / "2026-12-28.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
                encoding="utf-8",
            )
            cfg = MemGraphConfig(raw_memory_dir=str(raw), plugin_data_dir=str(root / "derived"))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                day = plugin.get_day("2026-12-28")
                assert day is not None
                self.assertEqual(len(day.events), 1)
                self.assertEqual(day.events[0].source_turns, 2)
                self.assertGreaterEqual(len(day.events[0].provenance), 2)

    def test_strict_temporal_hard_filter_returns_empty_for_missing_day(self) -> None:
        """Querying '昨天' (2026-12-27) when only 2026-12-28 has events MUST return 0 hits (zero leakage)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            (raw / "2026-12-28.jsonl").write_text(
                json.dumps(
                    {
                        "id": "today-1",
                        "timestamp": "2026-12-28T15:00:00",
                        "session_id": "s-today",
                        "role": "user",
                        "content": "完成核心网关令牌桶限流算法上线部署。",
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            cfg = MemGraphConfig(raw_memory_dir=str(raw), plugin_data_dir=str(root / "derived"))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                # Ask specifically about yesterday (2026-12-27) when active_day=2026-12-28
                res_yesterday = plugin.query("昨天做了什么", active_day="2026-12-28")
                self.assertEqual(res_yesterday.decision.detected_days, ["2026-12-27"])
                self.assertEqual(res_yesterday.hits, [], "Must NOT leak 2026-12-28 hits into 2026-12-27 query")

                # Ask specifically about 12月28日 -> MUST return 2026-12-28 hit with transparent metadata
                res_today = plugin.query("12月28日完成了什么", active_day="2026-12-28")
                self.assertEqual(res_today.decision.detected_days, ["2026-12-28"])
                self.assertTrue(len(res_today.hits) >= 1)
                self.assertTrue(all(h.day == "2026-12-28" for h in res_today.hits))
                event_hits = [h for h in res_today.hits if h.node_type == "event"]
                self.assertTrue(event_hits)
                self.assertIsNotNone(event_hits[0].event_kind)
                self.assertIsNotNone(event_hits[0].confidence)

    def test_extract_target_days_supports_chinese_and_relative_windows(self) -> None:
        ref = date(2026, 12, 28)
        self.assertEqual(extract_target_days("昨天做了什么", reference_day=ref), ["2026-12-27"])
        self.assertEqual(extract_target_days("12月27日的记录", reference_day=ref), ["2026-12-27"])
        self.assertEqual(extract_target_days("12-25 发生了什么", reference_day=ref), ["2026-12-25"])
        self.assertEqual(
            extract_target_days("最近3天做了什么", reference_day=ref),
            ["2026-12-28", "2026-12-27", "2026-12-26"],
        )


if __name__ == "__main__":
    unittest.main()
