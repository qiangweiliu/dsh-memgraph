"""Tests for L5 Transports: CLI, stdio MCP Server, and Local HTTP Daemon."""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.request
from pathlib import Path

from dsh_memgraph import DirectoryConfig, DshMemGraphPlugin, MemGraphConfig
from dsh_memgraph.transport.cli import main as cli_main
from dsh_memgraph.transport.daemon import LocalHTTPDaemon
from dsh_memgraph.transport.mcp_server import StdioMCPServer


class TestL5Transports(unittest.TestCase):
    def _create_workspace(self, root: Path) -> tuple[MemGraphConfig, Path]:
        ws = root / "workspaces"
        proj = ws / "gateway-svc"
        (proj / "src").mkdir(parents=True)
        (proj / "go.mod").write_text("module gateway-svc\n", encoding="utf-8")

        raw = root / "raw"
        raw.mkdir()
        (raw / "2026-12-27.md").write_text(
            "# 2026-12-27\n\n## 网关限流设计\n\n[2026-12-27 14:20] 在 gateway-svc/src 决定采用令牌桶限流算法保护核心接口。\n",
            encoding="utf-8",
        )
        cfg = MemGraphConfig(
            raw_memory_dir=str(raw),
            plugin_data_dir=str(root / "derived"),
            directory=DirectoryConfig(watch_roots=[str(ws)]),
        )
        return cfg, proj

    def test_mcp_server_v2_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, proj = self._create_workspace(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                mcp = StdioMCPServer(plugin)
                init_resp = mcp.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
                assert init_resp is not None
                self.assertEqual(init_resp["result"]["serverInfo"]["version"], "0.2.0")

                tools = mcp.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                assert tools is not None
                names = {t["name"] for t in tools["result"]["tools"]}
                self.assertTrue({"memory_query", "memory_sync", "memory_consolidate", "memory_detail"}.issubset(names))

                mcp.handle_message(
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "memory_sync", "arguments": {}}}
                )
                cons = mcp.handle_message(
                    {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "memory_consolidate", "arguments": {}}}
                )
                assert cons is not None
                self.assertFalse(cons["result"].get("isError", False))

                q = mcp.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "tools/call",
                        "params": {
                            "name": "memory_query",
                            "arguments": {"query": "当前项目的令牌桶限流", "cwd": str(proj / "src"), "hydrate": True},
                        },
                    }
                )
                assert q is not None
                payload = json.loads(q["result"]["content"][0]["text"])
                self.assertEqual(payload["decision"]["strategy"], "local")
                self.assertTrue(any("令牌桶" in h["summary"] for h in payload["hits"]))

    def test_local_http_daemon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, proj = self._create_workspace(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                daemon = LocalHTTPDaemon(plugin, host="127.0.0.1", port=0)
                host, port = daemon.start(background=True)
                base = f"http://{host}:{port}"
                try:
                    with urllib.request.urlopen(f"{base}/health", timeout=5) as r:
                        self.assertEqual(json.loads(r.read().decode("utf-8"))["status"], "ok")

                    sync_req = urllib.request.Request(
                        f"{base}/sync",
                        data=b"{}",
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(sync_req, timeout=5) as r:
                        sync_data = json.loads(r.read().decode("utf-8"))
                        self.assertEqual(sync_data["directory"]["projects_detected"], 1)

                    q_req = urllib.request.Request(
                        f"{base}/query",
                        data=json.dumps({"query": "当前项目令牌桶", "cwd": str(proj / "src")}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(q_req, timeout=5) as r:
                        q_data = json.loads(r.read().decode("utf-8"))
                        self.assertEqual(q_data["decision"]["strategy"], "local")
                        self.assertTrue(q_data["hits"])

                    with urllib.request.urlopen(f"{base}/stats", timeout=5) as r:
                        stats = json.loads(r.read().decode("utf-8"))
                        self.assertTrue(stats["fts5_enabled"])
                finally:
                    daemon.stop()

    def test_cli_v2_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg, _proj = self._create_workspace(root)
            cfg_file = root / "cfg.json"
            self.assertEqual(
                cli_main(
                    [
                        "init",
                        "--raw-dir",
                        cfg.raw_memory_dir,
                        "--data-dir",
                        cfg.plugin_data_dir,
                        "--watch-root",
                        cfg.directory.watch_roots[0],
                        "--out",
                        str(cfg_file),
                    ]
                ),
                0,
            )
            self.assertEqual(cli_main(["--config", str(cfg_file), "sync"]), 0)
            self.assertEqual(cli_main(["--config", str(cfg_file), "consolidate"]), 0)
            self.assertEqual(cli_main(["--config", str(cfg_file), "query", "令牌桶限流", "--json"]), 0)
            self.assertEqual(cli_main(["--config", str(cfg_file), "stats"]), 0)


if __name__ == "__main__":
    unittest.main()
