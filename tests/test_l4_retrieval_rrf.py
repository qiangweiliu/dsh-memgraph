"""Tests for L4: Context Grounding, Two-Stage Arbiter, 3-Arm PPR+FTS5+Vector RRF, and Hydration."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from dsh_memgraph import DirectoryConfig, DshMemGraphPlugin, MemGraphConfig
from dsh_memgraph.domain.models import QueryStrategy
from dsh_memgraph.domain.ports import EmbeddingPort


class _FakeEmbeddingPort(EmbeddingPort):
    """Deterministic toy embedding port mapping domain concepts into 4D semantic vectors."""

    def is_available(self) -> bool:
        return True

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for t in texts:
            low = t.lower()
            v = [
                1.0 if any(k in low for k in ("jwt", "auth", "鉴权", "登录", "令牌")) else 0.05,
                1.0 if any(k in low for k in ("sqlite", "wal", "账单", "对账", "billing")) else 0.05,
                1.0 if any(k in low for k in ("valkey", "redis", "缓存")) else 0.05,
                0.2,
            ]
            vectors.append(v)
        return vectors


class TestL4RetrievalRRF(unittest.TestCase):
    def _setup_plugin(self, tmp: Path, with_embeddings: bool = False) -> tuple[DshMemGraphPlugin, Path, Path]:
        ws = tmp / "ws"
        alpha = ws / "alpha-api"
        beta = ws / "beta-billing"
        (alpha / "src" / "auth").mkdir(parents=True)
        (alpha / "pyproject.toml").write_text("[project]\nname='alpha-api'\n", encoding="utf-8")
        (beta / "services").mkdir(parents=True)
        (beta / "package.json").write_text('{"name":"beta-billing"}\n', encoding="utf-8")

        raw = tmp / "raw"
        raw.mkdir()
        records = [
            {
                "id": "a1",
                "timestamp": "2026-12-26T10:00:00",
                "session_id": "s-a1",
                "cwd": str((alpha / "src" / "auth").resolve()),
                "tags": ["JWT", "Redis"],
                "content": "完成 alpha-api JWT 令牌刷新重构，并引入 Redis 分布式锁。",
            },
            {
                "id": "a2",
                "timestamp": "2026-12-27T11:00:00",
                "session_id": "s-a2",
                "cwd": str((alpha / "src" / "auth").resolve()),
                "tags": ["JWT", "OAuth"],
                "content": "补充 alpha-api auth 模块 JWT 过期校验与回归测试。",
            },
            {
                "id": "b1",
                "timestamp": "2026-12-26T15:00:00",
                "session_id": "s-b1",
                "cwd": str((beta / "services").resolve()),
                "tags": ["SQLite", "Billing"],
                "content": "完成 beta-billing 离线对账服务 SQLite WAL 模式并发优化。",
            },
        ]
        (raw / "memories.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
            encoding="utf-8",
        )
        cfg = MemGraphConfig(
            raw_memory_dir=str(raw),
            plugin_data_dir=str(tmp / "derived"),
            directory=DirectoryConfig(watch_roots=[str(ws)]),
        )
        plugin = DshMemGraphPlugin(cfg, embedding=_FakeEmbeddingPort() if with_embeddings else None)
        plugin.sync()
        return plugin, alpha, beta

    def test_arbitration_escalation_and_hydration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin, alpha, _beta = self._setup_plugin(Path(tmp), with_embeddings=False)
            try:
                # 1. Explicit LOCAL query inside alpha-api -> both PPR & FTS5 arms contribute
                res_local = plugin.query("当前项目的 JWT 刷新重构", cwd=str(alpha / "src" / "auth"))
                self.assertEqual(res_local.decision.strategy, QueryStrategy.LOCAL)
                self.assertIn("graph_ppr_local", res_local.decision.arms_used)
                self.assertIn("fts5_local", res_local.decision.arms_used)
                self.assertTrue(res_local.hits)
                self.assertFalse(any("beta-billing" in h.summary for h in res_local.hits))

                # 2. Temporal query -> GLOBAL
                res_day = plugin.query("2026-12-26 发生了哪些重要事件？", cwd=str(alpha))
                self.assertEqual(res_day.decision.strategy, QueryStrategy.GLOBAL)
                self.assertIn("2026-12-26", res_day.decision.detected_days)
                self.assertGreaterEqual(len(res_day.hits), 2)

                # 3. Ambiguous query inside alpha-api for beta-only topic -> HYBRID_ESCALATE escalates + hydrates
                res_esc = plugin.query("离线对账 SQLite WAL", cwd=str(alpha), hydrate=True)
                self.assertEqual(res_esc.decision.strategy, QueryStrategy.HYBRID_ESCALATE)
                self.assertTrue(res_esc.decision.escalated_to_global)
                self.assertTrue(any("SQLite" in h.summary for h in res_esc.hits))
                event_hits = [h for h in res_esc.hits if h.node_type == "event" and h.hydrated_snippets]
                self.assertTrue(event_hits)
                self.assertIn("SQLite WAL", event_hits[0].hydrated_snippets[0]["raw_content"])

                # 4. Ambiguous query with strong local hits -> HYBRID_ESCALATE stays local
                res_stay = plugin.query("JWT 过期校验与刷新", cwd=str(alpha / "src" / "auth"))
                self.assertEqual(res_stay.decision.strategy, QueryStrategy.HYBRID_ESCALATE)
                self.assertFalse(res_stay.decision.escalated_to_global)
                self.assertTrue(all(h.scope_used == "local" for h in res_stay.hits))
            finally:
                plugin.close()

    def test_three_arm_ppr_fts5_vector_rrf_fusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin, alpha, _beta = self._setup_plugin(Path(tmp), with_embeddings=True)
            try:
                # Query uses synonym "鉴权" which does NOT appear verbatim in the JWT event text,
                # proving the vector arm recalls it and fuses with PPR/FTS5 via RRF!
                res = plugin.query("当前项目鉴权机制", cwd=str(alpha / "src" / "auth"))
                self.assertIn("vector_local", res.decision.arms_used)
                self.assertTrue(res.hits)
                self.assertTrue(any("JWT" in h.summary for h in res.hits))
                self.assertTrue(any("vector_local" in h.arm_ranks for h in res.hits))
            finally:
                plugin.close()


if __name__ == "__main__":
    unittest.main()
