"""Multi-session concurrency, SQLite BEGIN IMMEDIATE contention, SSE isolation, and MCP proxy tests."""

from __future__ import annotations

import concurrent.futures
import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from dsh_memgraph import DirectoryConfig, DshMemGraphPlugin, MemGraphConfig
from dsh_memgraph.adapters.storage.sqlite_bundle import SQLiteBundle
from dsh_memgraph.adapters.storage.sqlite_graph import SQLiteGraphAdapter
from dsh_memgraph.domain.models import GraphNode, NodeType
from dsh_memgraph.transport.daemon import LocalHTTPDaemon
from dsh_memgraph.transport.mcp_server import StdioMCPServer


class TestMultiSessionConcurrency(unittest.TestCase):
    def _create_fixture(self, root: Path) -> tuple[MemGraphConfig, Path, Path]:
        ws = root / "workspaces"
        alpha = ws / "alpha-api"
        beta = ws / "beta-billing"
        (alpha / "src").mkdir(parents=True)
        (alpha / "pyproject.toml").write_text("[project]\nname='alpha-api'\n", encoding="utf-8")
        (beta / "services").mkdir(parents=True)
        (beta / "package.json").write_text('{"name":"beta-billing"}\n', encoding="utf-8")

        raw = root / "raw"
        raw.mkdir()
        records = [
            {
                "id": "a1",
                "timestamp": "2026-12-26T10:00:00",
                "session_id": "s-alpha",
                "cwd": str((alpha / "src").resolve()),
                "tags": ["JWT", "Redis"],
                "content": "完成 alpha-api JWT 鉴权和 Redis 缓存改造。",
            },
            {
                "id": "b1",
                "timestamp": "2026-12-26T15:00:00",
                "session_id": "s-beta",
                "cwd": str((beta / "services").resolve()),
                "tags": ["SQLite", "WAL"],
                "content": "完成 beta-billing SQLite WAL 并发写入迁移。",
            },
        ]
        (raw / "2026-12-26.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
            encoding="utf-8",
        )
        cfg = MemGraphConfig(
            raw_memory_dir=str(raw),
            plugin_data_dir=str(root / "derived"),
            directory=DirectoryConfig(watch_roots=[str(ws)]),
        )
        return cfg, alpha, beta

    def test_concurrent_mixed_read_write_threads(self) -> None:
        """8 concurrent sessions interleaving query(), sync(), and consolidate() without deadlocks or errors."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, alpha, beta = self._create_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()

                def _worker(idx: int) -> str:
                    sid = f"sess-{idx}"
                    if idx % 3 == 0:
                        plugin.sync(session_id=sid)
                    elif idx % 3 == 1:
                        plugin.consolidate(session_id=sid)
                    res = plugin.query(
                        "JWT Redis" if idx % 2 == 0 else "SQLite WAL",
                        session_id=sid,
                        cwd=str(alpha if idx % 2 == 0 else beta),
                    )
                    self.assertGreaterEqual(len(res.hits), 1)
                    return sid

                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                    results = list(pool.map(_worker, range(16)))
                self.assertEqual(len(results), 16)
                stats = plugin.get_stats()
                self.assertGreater(stats["nodes_total"], 0)

    def test_two_independent_sqlite_bundles_concurrent_writes(self) -> None:
        """Two independent SQLite connections writing to the same DB concurrently succeed under BEGIN IMMEDIATE + WAL."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "shared.sqlite3"
            bundle_a = SQLiteBundle(db_path)
            bundle_b = SQLiteBundle(db_path)
            try:
                graph_a = SQLiteGraphAdapter(bundle_a)
                graph_b = SQLiteGraphAdapter(bundle_b)

                def _write_batch(adapter: SQLiteGraphAdapter, prefix: str, count: int) -> None:
                    for i in range(count):
                        adapter.upsert_node(
                            GraphNode(
                                node_id=f"ent:{prefix}_{i}",
                                node_type=NodeType.ENTITY,
                                label=f"{prefix} entity {i}",
                                properties={"summary": f"concurrent node {prefix}-{i}"},
                            )
                        )

                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    f1 = pool.submit(_write_batch, graph_a, "procA", 30)
                    f2 = pool.submit(_write_batch, graph_b, "procB", 30)
                    f1.result()
                    f2.result()

                all_nodes = graph_a.list_nodes(NodeType.ENTITY)
                node_ids = {n.node_id for n in all_nodes}
                self.assertEqual(len(node_ids), 60)
                self.assertIn("ent:procA_29", node_ids)
                self.assertIn("ent:procB_29", node_ids)
            finally:
                bundle_a.close()
                bundle_b.close()

    def test_session_scoped_sse_and_status_isolation(self) -> None:
        """Two concurrent SSE subscribers pinned to sess-A and sess-B receive strictly isolated event streams."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, alpha, beta = self._create_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                daemon = LocalHTTPDaemon(plugin, host="127.0.0.1", port=0)
                host, port = daemon.start(background=True)
                base = f"http://{host}:{port}"
                try:
                    events_a: list[dict] = []
                    events_b: list[dict] = []
                    ready_a = threading.Event()
                    ready_b = threading.Event()

                    def _listen(sid: str, sink: list[dict], ready: threading.Event) -> None:
                        with urllib.request.urlopen(f"{base}/events?session_id={sid}", timeout=8) as resp:
                            for raw_line in resp:
                                line = raw_line.decode("utf-8").strip()
                                if not line.startswith("data: "):
                                    continue
                                msg = json.loads(line[6:])
                                sink.append(msg)
                                if msg.get("event") == "snapshot":
                                    ready.set()
                                if msg.get("event") == "run_finished":
                                    break

                    ta = threading.Thread(target=_listen, args=("sess-A", events_a, ready_a), daemon=True)
                    tb = threading.Thread(target=_listen, args=("sess-B", events_b, ready_b), daemon=True)
                    ta.start()
                    tb.start()
                    self.assertTrue(ready_a.wait(timeout=3.0))
                    self.assertTrue(ready_b.wait(timeout=3.0))

                    # Send sess-A query via JSON body, sess-B query via X-DSH-Session-Id header
                    req_a = urllib.request.Request(
                        f"{base}/query",
                        data=json.dumps({"query": "JWT 鉴权", "session_id": "sess-A", "cwd": str(alpha)}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    req_b = urllib.request.Request(
                        f"{base}/query",
                        data=json.dumps({"query": "SQLite WAL", "cwd": str(beta)}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-DSH-Session-Id": "sess-B"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req_a, timeout=5) as r:
                        self.assertEqual(r.status, 200)
                    with urllib.request.urlopen(req_b, timeout=5) as r:
                        self.assertEqual(r.status, 200)

                    ta.join(timeout=4.0)
                    tb.join(timeout=4.0)

                    non_snap_a = [m for m in events_a if m.get("event") != "snapshot"]
                    non_snap_b = [m for m in events_b if m.get("event") != "snapshot"]
                    self.assertTrue(non_snap_a)
                    self.assertTrue(non_snap_b)
                    self.assertTrue(all(m.get("session_id") == "sess-A" for m in non_snap_a))
                    self.assertTrue(all(m.get("session_id") == "sess-B" for m in non_snap_b))

                    # Verify /traces?session_id=... and /status?session_id=...
                    with urllib.request.urlopen(f"{base}/traces?session_id=sess-A", timeout=5) as r:
                        tr_a = json.loads(r.read().decode("utf-8"))
                        self.assertEqual(len(tr_a["runs"]), 1)
                        self.assertEqual(tr_a["runs"][0]["session_id"], "sess-A")

                    with urllib.request.urlopen(f"{base}/status?session_id=sess-B", timeout=5) as r:
                        st_b = json.loads(r.read().decode("utf-8"))
                        self.assertEqual(st_b["session_id"], "sess-B")
                        self.assertEqual(st_b["total_runs"], 1)
                        self.assertIn("sess-A", st_b["sessions"])
                        self.assertIn("sess-B", st_b["sessions"])
                finally:
                    daemon.stop()

    def test_mcp_daemon_proxy_mode_end_to_end(self) -> None:
        """Multiple StdioMCPServer proxy instances forward tool calls concurrently to one shared LocalHTTPDaemon."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, alpha, beta = self._create_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                daemon = LocalHTTPDaemon(plugin, host="127.0.0.1", port=0)
                host, port = daemon.start(background=True)
                base = f"http://{host}:{port}"
                try:
                    mcp_1 = StdioMCPServer(daemon_url=base, default_session_id="mcp-win-1")
                    mcp_2 = StdioMCPServer(daemon_url=base, default_session_id="mcp-win-2")

                    # Sync through proxy 1
                    sync_resp = mcp_1.handle_message(
                        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "memory_sync", "arguments": {}}}
                    )
                    assert sync_resp is not None
                    self.assertFalse(sync_resp["result"].get("isError", False))

                    # Concurrent queries from proxy 1 and proxy 2
                    def _call_query(server: StdioMCPServer, req_id: int, q: str, cwd: Path) -> dict:
                        resp = server.handle_message(
                            {
                                "jsonrpc": "2.0",
                                "id": req_id,
                                "method": "tools/call",
                                "params": {
                                    "name": "memory_query",
                                    "arguments": {"query": q, "cwd": str(cwd)},
                                },
                            }
                        )
                        assert resp is not None
                        self.assertFalse(resp["result"].get("isError", False))
                        return json.loads(resp["result"]["content"][0]["text"])

                    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                        f1 = pool.submit(_call_query, mcp_1, 2, "JWT Redis", alpha)
                        f2 = pool.submit(_call_query, mcp_2, 3, "SQLite WAL", beta)
                        r1, r2 = f1.result(), f2.result()

                    self.assertGreaterEqual(len(r1["hits"]), 1)
                    self.assertGreaterEqual(len(r2["hits"]), 1)

                    # Also verify memory_days & memory_graph_stats through proxy
                    stats_resp = mcp_2.handle_message(
                        {
                            "jsonrpc": "2.0",
                            "id": 4,
                            "method": "tools/call",
                            "params": {"name": "memory_graph_stats", "arguments": {"include_mermaid": True}},
                        }
                    )
                    assert stats_resp is not None
                    stats_payload = json.loads(stats_resp["result"]["content"][0]["text"])
                    self.assertIn("stats", stats_payload)
                    self.assertIn("mermaid", stats_payload)

                    # Confirm traces are tagged by session_id on the shared daemon
                    runs_1 = plugin.list_execution_runs(session_id="mcp-win-1")
                    runs_2 = plugin.list_execution_runs(session_id="mcp-win-2")
                    self.assertGreaterEqual(len(runs_1), 2)  # sync + query
                    self.assertGreaterEqual(len(runs_2), 1)  # query
                finally:
                    daemon.stop()


if __name__ == "__main__":
    unittest.main()
