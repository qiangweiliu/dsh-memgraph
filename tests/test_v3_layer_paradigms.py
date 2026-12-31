"""End-to-end tests verifying all v3 layer paradigms across L0 -> L5."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from dsh_memgraph import (
    DirectoryConfig,
    DshMemGraphPlugin,
    EmbeddingConfig,
    MemGraphConfig,
)
from dsh_memgraph.adapters.storage.sqlite_bundle import SCHEMA_VERSION
from dsh_memgraph.domain.models import EdgeType, GraphView, NodeType
from dsh_memgraph.ingestion.summarization.extractors import normalize_semantic_text
from dsh_memgraph.retrieval.arbiter import select_active_views
from dsh_memgraph.transport.daemon import LocalHTTPDaemon
from dsh_memgraph.transport.mcp_server import StdioMCPServer


class TestV3LayerParadigms(unittest.TestCase):
    def test_l1a_simplemem_compression_foresight_and_cognitive_taxonomy(self) -> None:
        normalized = normalize_semantic_text(
            "昨天改了那个脚本，明天再验证一遍",
            day="2026-12-29",
            known_paths=["C:/ws/deploy_sync.py"],
            known_entities=["deploy_sync.py"],
        )
        self.assertIn("昨天(2026-12-28)", normalized)
        self.assertIn("明天(2026-12-30)", normalized)
        self.assertIn("那个脚本[deploy_sync.py]", normalized)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            proj = ws / "payments-svc"
            proj.mkdir(parents=True)
            (proj / "pyproject.toml").write_text('[project]\nname = "payments-svc"\n', encoding="utf-8")

            raw = root / "raw"
            raw.mkdir()
            (raw / "2026-12-28.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "id": "r1",
                                "timestamp": "2026-12-28T10:00:00",
                                "session_id": "s1",
                                "role": "user",
                                "cwd": str(proj),
                                "content": "payments-svc 支付回调连接池超时报错，排查定位到 pool_size=5 太小，改为 32 并验证通过。",
                            },
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            {
                                "id": "r2",
                                "timestamp": "2026-12-28T10:05:00",
                                "session_id": "s1",
                                "role": "user",
                                "cwd": str(proj),
                                "content": "下次发布前记得补充压测脚本验证连接池峰值。",
                            },
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            {
                                "id": "r3",
                                "timestamp": "2026-12-28T11:00:00",
                                "session_id": "s2",
                                "role": "user",
                                "cwd": str(proj),
                                "content": "payments-svc 缓存选用 Redis 支撑幂等去重。",
                            },
                            ensure_ascii=False,
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            (raw / "2026-12-29.jsonl").write_text(
                json.dumps(
                    {
                        "id": "r4",
                        "timestamp": "2026-12-29T09:30:00",
                        "session_id": "s3",
                        "role": "user",
                        "cwd": str(proj),
                        "content": "再次确认 payments-svc 缓存使用 Redis，并已彻底修复昨天回调超时问题。",
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )

            cfg = MemGraphConfig(
                raw_memory_dir=str(raw),
                plugin_data_dir=str(root / "data"),
                directory=DirectoryConfig(watch_roots=[str(ws)]),
                embedding=EmbeddingConfig(local_fallback=True),
            )
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync(force=True)
                # Schema v3 + Int8 BLOB vectors + Event-sourced log
                assert plugin.container.sqlite_bundle is not None
                ver = plugin.container.sqlite_bundle.conn.execute(
                    "SELECT MAX(version) FROM schema_migrations"
                ).fetchone()[0]
                self.assertEqual(ver, SCHEMA_VERSION)
                self.assertGreaterEqual(ver, 3)

                vec_row = plugin.container.sqlite_bundle.conn.execute(
                    "SELECT embedding_blob, dim FROM search_vectors LIMIT 1"
                ).fetchone()
                self.assertIsNotNone(vec_row)
                self.assertIsNotNone(vec_row["embedding_blob"])
                self.assertGreater(int(vec_row["dim"]), 0)

                ev_log = plugin.list_event_log(limit=20)
                self.assertTrue(any(e["op_type"] == "day_delta_committed" for e in ev_log))

                # EverMemOS Foresight nodes materialized
                foresights = plugin.list_foresight_items()
                self.assertTrue(any("压测脚本" in f["summary"] for f in foresights))

                # Hindsight belief reinforcement across 2 days for payments-svc -> Redis
                claims = plugin.list_fact_claims(only_valid=True)
                redis_claims = [c for c in claims if str(c.properties.get("object", "")).lower() == "redis"]
                self.assertTrue(redis_claims)
                self.assertGreaterEqual(redis_claims[0].support_count, 2)

                # Sleep-Time Compute consolidation: distills Procedural Playbooks + evolves events
                rep = plugin.consolidate()
                self.assertGreaterEqual(rep.procedural_rules_distilled, 1)
                playbooks = plugin.list_procedural_playbooks()
                self.assertTrue(any("连接池" in pb["summary"] or "超时" in pb["summary"] for pb in playbooks))

                # Verify causal graph_view edges exist
                causal_edges = [
                    e
                    for e in plugin.container.graph_store.list_edges(only_valid=True)
                    if e.graph_view == GraphView.CAUSAL
                ]
                self.assertTrue(causal_edges)

                # Filesystem-Native MEMORY_INDEX.md projection written on disk (<= 200 lines)
                mem_idx = plugin.export_memory_index_markdown(write_to_disk=False)
                self.assertTrue(Path(mem_idx["path"]).exists())
                self.assertLessEqual(mem_idx["line_count"], 200)
                self.assertIn("Procedural Playbooks", mem_idx["content"])
                self.assertIn("Pending Foresight", mem_idx["content"])

    def test_l1b_repo_map_pagerank_and_scoped_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            proj = ws / "demo-app"
            proj.mkdir(parents=True)
            (proj / "pyproject.toml").write_text('[project]\nname = "demo-app"\n', encoding="utf-8")
            (proj / "AGENTS.md").write_text(
                "# Agent Rules\n- Always run unit tests before committing.\n- Never hardcode API secrets in source.\n",
                encoding="utf-8",
            )
            # core.py is imported by 3 siblings -> must get highest PageRank score
            (proj / "core.py").write_text('"""Core shared engine."""\nVALUE = 1\n', encoding="utf-8")
            (proj / "service_a.py").write_text("from core import VALUE\n", encoding="utf-8")
            (proj / "service_b.py").write_text("import core\n", encoding="utf-8")
            (proj / "worker_c.py").write_text("from .core import VALUE\n", encoding="utf-8")

            raw = root / "raw"
            raw.mkdir()
            cfg = MemGraphConfig(
                raw_memory_dir=str(raw),
                plugin_data_dir=str(root / "data"),
                directory=DirectoryConfig(watch_roots=[str(ws)]),
            )
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync(force=True)
                projects = plugin.list_projects()
                self.assertEqual(len(projects), 1)
                ranks = projects[0]["file_ranks"]
                self.assertIn("core.py", ranks)
                self.assertEqual(next(iter(ranks.keys())), "core.py")

                scoped = plugin.get_scoped_rules_for_cwd(str(proj))
                self.assertTrue(any("unit tests" in r for r in scoped))
                self.assertTrue(any("API secrets" in r for r in scoped))

    def test_l4_magma_views_late_interaction_crag_and_l5_mcp_otel(self) -> None:
        self.assertEqual(select_active_views("为什么连接池报错超时", []), ["causal", "spatial", "semantic"])
        self.assertEqual(select_active_views("auth 模块目录在哪", []), ["spatial", "semantic"])
        self.assertEqual(select_active_views("昨天发生了什么", ["2026-12-28"]), ["temporal", "semantic"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            proj = ws / "gateway"
            proj.mkdir(parents=True)
            (proj / "go.mod").write_text("module gateway\n", encoding="utf-8")
            (proj / "AGENTS.md").write_text("- Keep gateway handlers lock-free.\n", encoding="utf-8")
            raw = root / "raw"
            raw.mkdir()
            (raw / "2026-12-28.jsonl").write_text(
                json.dumps(
                    {
                        "id": "g1",
                        "timestamp": "2026-12-28T15:00:00",
                        "session_id": "sg1",
                        "role": "user",
                        "cwd": str(proj),
                        "content": "gateway 限流报错 429，排查后改用令牌桶算法并设置 burst=120 解决。",
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )

            cfg = MemGraphConfig(
                raw_memory_dir=str(raw),
                plugin_data_dir=str(root / "data"),
                directory=DirectoryConfig(watch_roots=[str(ws)]),
                embedding=EmbeddingConfig(local_fallback=True),
            )
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync(force=True)
                plugin.consolidate()

                # L4 query with W3C traceparent propagation + Late Interaction + CRAG verdict
                tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
                res = plugin.query("gateway 限流报错 429 怎么解决", cwd=str(proj), traceparent=tp)
                self.assertEqual(res.decision.trace_id, "4bf92f3577b34da6a3ce929d0e0e4736")
                self.assertIn("causal", res.decision.active_views)
                self.assertEqual(res.decision.crag_verdict, "correct")
                self.assertTrue(res.hits)

                # Unrelated nonsense query -> CRAG evaluates as incorrect
                unrelated = plugin.query("zzzz_nonexistent_quantum_banana_9999")
                self.assertEqual(unrelated.decision.crag_verdict, "incorrect")

                # L5 MCP Resources + Subscriptions + _meta.traceparent
                mcp = StdioMCPServer(plugin)
                init_resp = mcp.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
                assert init_resp is not None
                self.assertIn("resources", init_resp["result"]["capabilities"])
                self.assertTrue(init_resp["result"]["capabilities"]["resources"]["subscribe"])

                list_resp = mcp.handle_message({"jsonrpc": "2.0", "id": 2, "method": "resources/list"})
                assert list_resp is not None
                uris = {r["uri"] for r in list_resp["result"]["resources"]}
                self.assertIn("memgraph://memory-index", uris)
                self.assertIn("memgraph://procedural/playbooks", uris)
                self.assertIn("memgraph://foresight/pending", uris)

                read_resp = mcp.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "resources/read",
                        "params": {"uri": "memgraph://memory-index", "_meta": {"traceparent": tp}},
                    }
                )
                assert read_resp is not None
                self.assertIn("dsh-memgraph MEMORY_INDEX", read_resp["result"]["contents"][0]["text"])

                sub_resp = mcp.handle_message(
                    {"jsonrpc": "2.0", "id": 4, "method": "resources/subscribe", "params": {"uri": "memgraph://today"}}
                )
                assert sub_resp is not None
                self.assertTrue(sub_resp["result"]["subscribed"])

                tool_resp = mcp.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "tools/call",
                        "params": {
                            "name": "memory_query",
                            "arguments": {"query": "令牌桶限流"},
                            "_meta": {"traceparent": tp},
                        },
                    }
                )
                assert tool_resp is not None
                tool_data = json.loads(tool_resp["result"]["content"][0]["text"])
                self.assertEqual(tool_data["decision"]["trace_id"], "4bf92f3577b34da6a3ce929d0e0e4736")

                # L5 HTTP Daemon endpoints + idle Sleep-Time worker
                daemon = LocalHTTPDaemon(plugin, host="127.0.0.1", port=0, idle_sleep_seconds=0.35)
                host, port = daemon.start(background=True)
                base = f"http://{host}:{port}"
                try:
                    with urllib.request.urlopen(f"{base}/resources", timeout=5) as r:
                        rlist = json.loads(r.read().decode("utf-8"))
                        self.assertGreaterEqual(len(rlist["resources"]), 5)

                    with urllib.request.urlopen(f"{base}/procedural", timeout=5) as r:
                        pb = json.loads(r.read().decode("utf-8"))
                        self.assertTrue(pb["playbooks"])

                    req = urllib.request.Request(
                        f"{base}/push-context",
                        data=json.dumps({"query": "令牌桶限流", "cwd": str(proj)}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "traceparent": tp},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as r:
                        pc = json.loads(r.read().decode("utf-8"))
                        self.assertTrue(pc["scoped_rules"])
                        self.assertTrue(pc["procedural"])
                        self.assertEqual(pc["query_result"]["decision"]["trace_id"], "4bf92f3577b34da6a3ce929d0e0e4736")

                    # Trigger /sync then wait briefly for idle Sleep-Time worker to run
                    sync_req = urllib.request.Request(
                        f"{base}/sync",
                        data=b'{"force":false}',
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(sync_req, timeout=5) as r:
                        self.assertEqual(r.status, 200)
                    time.sleep(0.75)
                    runs = plugin.list_execution_runs(limit=10)
                    self.assertTrue(any(run.get("session_id") == "sleep-time-worker" for run in runs))
                finally:
                    daemon.stop()


if __name__ == "__main__":
    unittest.main()
