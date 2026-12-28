"""Tests for L2: Bi-temporal fact invalidation, incremental delta sync, and L2C Consolidation."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from dsh_memgraph import DirectoryConfig, DshMemGraphPlugin, MemGraphConfig
from dsh_memgraph.domain.models import NodeType


class TestL2TemporalAndConsolidation(unittest.TestCase):
    def test_bitemporal_invalidation_and_time_travel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            alpha = ws / "alpha-api"
            (alpha / "src").mkdir(parents=True)
            (alpha / "pyproject.toml").write_text("[project]\nname='alpha-api'\n", encoding="utf-8")

            raw = root / "raw"
            raw.mkdir()
            (raw / "2026-12-26.jsonl").write_text(
                json.dumps(
                    {
                        "id": "d1",
                        "timestamp": "2026-12-26T10:00:00",
                        "cwd": str((alpha / "src").resolve()),
                        "tags": ["Redis", "alpha_api"],
                        "content": "架构确定 alpha-api 缓存采用 Redis 作为会话存储。",
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )

            cfg = MemGraphConfig(
                raw_memory_dir=str(raw),
                plugin_data_dir=str(root / "derived"),
                directory=DirectoryConfig(watch_roots=[str(ws)]),
            )
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                claims_day1 = plugin.list_fact_claims(only_valid=True)
                self.assertEqual(len(claims_day1), 1)
                self.assertEqual(claims_day1[0].properties["object"], "Redis")
                redis_edge_id = claims_day1[0].edge_id

                # Add Day 2 migration fact -> incrementally invalidates Redis without deleting it
                (raw / "2026-12-27.jsonl").write_text(
                    json.dumps(
                        {
                            "id": "d2",
                            "timestamp": "2026-12-27T16:30:00",
                            "cwd": str((alpha / "src").resolve()),
                            "tags": ["Valkey", "alpha-api"],
                            "content": "决定将 alpha-api 缓存迁移到 Valkey 以规避协议风险。",
                        },
                        ensure_ascii=False,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                plugin.sync()

                # Currently valid claim is Valkey
                active_claims = plugin.list_fact_claims(only_valid=True)
                self.assertEqual(len(active_claims), 1)
                self.assertEqual(active_claims[0].properties["object"], "Valkey")
                self.assertEqual(active_claims[0].supersedes_edge_id, redis_edge_id)

                # Historical audit trail preserves invalidated Redis claim with invalid_at bound
                all_claims = plugin.list_fact_claims(only_valid=False)
                self.assertEqual(len(all_claims), 2)
                redis_edge = next(e for e in all_claims if e.edge_id == redis_edge_id)
                self.assertEqual(redis_edge.invalid_at, "2026-12-27T16:30:00")

                # Time-travel query as_of 2026-12-26T12:00:00 sees Redis as valid!
                past_claims = plugin.list_fact_claims(only_valid=True, as_of="2026-12-26T12:00:00")
                self.assertEqual(len(past_claims), 1)
                self.assertEqual(past_claims[0].properties["object"], "Redis")

                # L2C Consolidation: merges alpha_api & alpha-api entities and builds community summaries
                report = plugin.consolidate()
                self.assertGreaterEqual(report.entities_merged, 1)
                self.assertGreaterEqual(report.communities_updated, 1)

                entities = plugin.container.graph_store.list_nodes(node_type=NodeType.ENTITY)
                alpha_entities = [e for e in entities if "alpha" in e.label.lower()]
                self.assertEqual(len(alpha_entities), 1)
                self.assertGreaterEqual(len(alpha_entities[0].aliases), 2)
                self.assertTrue(plugin.list_communities())


if __name__ == "__main__":
    unittest.main()
