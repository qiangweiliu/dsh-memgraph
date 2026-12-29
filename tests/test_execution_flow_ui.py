"""Tests for real-time execution flow telemetry, Flow UI (/ui), and SSE streaming (/events)."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from dsh_memgraph import DirectoryConfig, DshMemGraphPlugin, MemGraphConfig
from dsh_memgraph.transport.daemon import LocalHTTPDaemon


class TestExecutionFlowUIAndSSE(unittest.TestCase):
    def _create_fixture(self, root: Path) -> tuple[MemGraphConfig, Path]:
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
                "session_id": "s1",
                "cwd": str((alpha / "src").resolve()),
                "tags": ["JWT", "Redis"],
                "content": "完成 alpha-api JWT 鉴权模块优化。",
            },
            {
                "id": "b1",
                "timestamp": "2026-12-26T15:00:00",
                "session_id": "s2",
                "cwd": str((beta / "services").resolve()),
                "tags": ["SQLite", "WAL"],
                "content": "完成 beta-billing 离线对账 SQLite WAL 迁移。",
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
        return cfg, alpha

    def test_all_three_pipelines_emit_stage_traces_and_escalation_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, alpha = self._create_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                # 1. Sync pipeline
                sync_report = plugin.sync()
                sync_run = plugin.get_execution_run(sync_report["run_id"])
                assert sync_run is not None
                self.assertEqual(sync_run["pipeline"], "sync")
                self.assertEqual(sync_run["status"], "done")
                self.assertEqual(sync_run["stages"]["s_dir_scan"]["state"], "done")
                self.assertEqual(sync_run["stages"]["s_sum_sync"]["state"], "done")
                self.assertEqual(sync_run["stages"]["s_graph_delta"]["state"], "done")

                # 2. Consolidate pipeline
                plugin.consolidate()
                cons_runs = [r for r in plugin.list_execution_runs() if r["pipeline"] == "consolidate"]
                self.assertTrue(cons_runs)
                self.assertEqual(cons_runs[0]["stages"]["c_community"]["state"], "done")

                # 3. Query pipeline triggering LOCAL -> GLOBAL escalation
                res = plugin.query("离线对账 SQLite WAL", cwd=str(alpha), hydrate=True)
                self.assertTrue(res.decision.escalated_to_global)
                q_runs = [r for r in plugin.list_execution_runs() if r["pipeline"] == "query"]
                self.assertTrue(q_runs)
                latest_q = q_runs[0]
                self.assertEqual(latest_q["stages"]["q_arbiter"]["state"], "done")
                self.assertEqual(latest_q["stages"]["q_escalate"]["state"], "escalated")
                self.assertEqual(latest_q["stages"]["q_hydrate"]["state"], "done")
                self.assertEqual(latest_q["stages"]["q_arm_vec"]["state"], "skipped")

                status = plugin.get_execution_status()
                self.assertFalse(status["busy"])
                self.assertEqual(status["pipeline"], "query")
                self.assertGreaterEqual(status["total_runs"], 3)

    def test_daemon_flow_ui_status_traces_and_live_sse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, alpha = self._create_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                daemon = LocalHTTPDaemon(plugin, host="127.0.0.1", port=0)
                host, port = daemon.start(background=True)
                base = f"http://{host}:{port}"
                try:
                    # 1. GET /ui returns interactive Flow + 3D Graph dashboard (100% offline, zero CDN)
                    with urllib.request.urlopen(f"{base}/ui", timeout=5) as r:
                        html = r.read().decode("utf-8")
                        self.assertIn("flowSvg", html)
                        self.assertIn("graph3dCanvas", html)
                        self.assertIn("tabGraph3d", html)
                        self.assertIn("EventSource", html)
                        self.assertIn("/events", html)
                        self.assertIn("dsh-memgraph:toggle-dock", html)
                        self.assertNotIn("unpkg.com", html)
                        self.assertNotIn("jsdelivr.net", html)
                        self.assertNotIn("cdnjs.cloudflare.com", html)

                    # 1b. GET /graph3d defaults to the 3D Knowledge Graph view
                    with urllib.request.urlopen(f"{base}/graph3d", timeout=5) as r:
                        g3d_html = r.read().decode("utf-8")
                        self.assertIn('DEFAULT_VIEW = "graph3d"', g3d_html)
                        self.assertIn("graph3dCanvas", g3d_html)

                    # 1c. GET /graph-data returns structured nodes, edges, and stats
                    with urllib.request.urlopen(f"{base}/graph-data?include_invalidated=1", timeout=5) as r:
                        gd = json.loads(r.read().decode("utf-8"))
                        self.assertGreater(len(gd["nodes"]), 0)
                        self.assertGreater(len(gd["edges"]), 0)
                        self.assertIn("by_type", gd["stats"])
                        self.assertIn("by_scope", gd["stats"])
                        sample_node = gd["nodes"][0]
                        self.assertIn("id", sample_node)
                        self.assertIn("type", sample_node)
                        self.assertIn("degree", sample_node)

                    with urllib.request.urlopen(f"{base}/graph-data?scope=local", timeout=5) as r:
                        gd_local = json.loads(r.read().decode("utf-8"))
                        self.assertTrue(all(n["scope"] == "local" for n in gd_local["nodes"]))

                    # 2. GET /status & /traces
                    with urllib.request.urlopen(f"{base}/status", timeout=5) as r:
                        st = json.loads(r.read().decode("utf-8"))
                        self.assertEqual(st["status"], "done")

                    with urllib.request.urlopen(f"{base}/traces", timeout=5) as r:
                        tr = json.loads(r.read().decode("utf-8"))
                        self.assertGreaterEqual(len(tr["runs"]), 1)

                    # 3. Live SSE stream receives snapshot + real-time query execution events
                    received_events: list[str] = []
                    sse_ready = threading.Event()

                    def _reader() -> None:
                        with urllib.request.urlopen(f"{base}/events", timeout=8) as resp:
                            for raw_line in resp:
                                line = raw_line.decode("utf-8").strip()
                                if line.startswith("data: "):
                                    msg = json.loads(line[6:])
                                    ev_type = msg.get("event", "")
                                    received_events.append(ev_type)
                                    if ev_type == "snapshot":
                                        sse_ready.set()
                                    if ev_type == "run_finished":
                                        break

                    t = threading.Thread(target=_reader, daemon=True)
                    t.start()
                    self.assertTrue(sse_ready.wait(timeout=3.0), "SSE snapshot did not arrive in time")

                    q_req = urllib.request.Request(
                        f"{base}/query",
                        data=json.dumps({"query": "当前项目 JWT 鉴权", "cwd": str(alpha / "src")}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(q_req, timeout=5) as r:
                        self.assertEqual(r.status, 200)

                    t.join(timeout=4.0)
                    self.assertIn("snapshot", received_events)
                    self.assertIn("run_started", received_events)
                    self.assertIn("stage_updated", received_events)
                    self.assertIn("run_finished", received_events)
                finally:
                    daemon.stop()


if __name__ == "__main__":
    unittest.main()
