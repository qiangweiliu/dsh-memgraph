"""Tests for lightweight directory map (Tree-as-a-Map), cross-workspace directory locator,
and out-of-band external modification drift detection (Stat-Merkle fingerprints + stale_paths)."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from dsh_memgraph import DirectoryConfig, DshMemGraphPlugin, MemGraphConfig
from dsh_memgraph.transport.daemon import LocalHTTPDaemon
from dsh_memgraph.transport.mcp_server import StdioMCPServer


class TestDirectoryMapAndExternalDrift(unittest.TestCase):
    def _create_fixture(self, root: Path) -> tuple[MemGraphConfig, Path, Path]:
        ws = root / "workspaces"
        alpha = ws / "alpha-api"
        (alpha / "src" / "auth").mkdir(parents=True)
        (alpha / "tests").mkdir(parents=True)
        (alpha / "pyproject.toml").write_text(
            '[project]\nname = "alpha-api"\ndescription = "Alpha authentication gateway"\n',
            encoding="utf-8",
        )
        (alpha / "README.md").write_text("# Alpha API\nHandles JWT auth and Redis sessions.\n", encoding="utf-8")
        (alpha / "src" / "auth" / "jwt_handler.py").write_text("def verify(): pass\n", encoding="utf-8")
        (alpha / "tests" / "test_auth.py").write_text("def test_ok(): pass\n", encoding="utf-8")

        beta = ws / "beta-ime"
        (beta / "test").mkdir(parents=True)
        (beta / "README.md").write_text("# Beta IME\nShift key indicator.\n", encoding="utf-8")
        (beta / "BetaIme.cpp").write_text("int main(){return 0;}\n", encoding="utf-8")

        raw = root / "raw"
        raw.mkdir()
        (raw / "2026-12-28.jsonl").write_text(
            json.dumps(
                {
                    "id": "e1",
                    "timestamp": "2026-12-28T11:30:00",
                    "cwd": str((alpha / "src" / "auth").resolve()),
                    "content": "完成 alpha-api 令牌桶限流与 JWT 鉴权刷新逻辑重构。",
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
        return cfg, ws, alpha

    def test_out_of_band_nested_addition_triggers_auto_rescan_on_locate(self) -> None:
        """T1: Creating a nested dir/file completely outside the Agent (no sync/watcher) is caught on locate."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, ws, alpha = self._create_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()

                # Out-of-band external edit 2 levels deep WITHOUT calling sync()
                new_mod = alpha / "src" / "billing_v2"
                new_mod.mkdir(parents=True)
                (new_mod / "invoice_engine.py").write_text("def calc(): return 1\n", encoding="utf-8")

                # Locate with force_check=True detects external drift and immediately finds the new dir
                loc = plugin.locate_directories("invoice_engine", force_check=True)
                self.assertTrue(loc["drift"]["drift_detected"])
                self.assertTrue(loc["drift"]["rescanned"])
                self.assertTrue(any("billing_v2" in p for p in loc["drift"]["added_dirs"]))
                self.assertTrue(loc["matches"])
                self.assertEqual(loc["matches"][0]["name"], "billing_v2")
                self.assertIn("invoice_engine.py", loc["matches"][0]["sample_files"])

    def test_out_of_band_inplace_readme_edit_detected_even_when_dir_mtime_unchanged(self) -> None:
        """T2: In-place README edit (where Windows NTFS dir mtime does not change) is caught by content_fingerprint."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _ws, alpha = self._create_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                readme = alpha / "README.md"
                # Force a distinct mtime_ns + size change on README.md in place
                new_text = "# Alpha API\nNow migrated to GraphQL federation and OAuth2 PKCE.\n"
                readme.write_text(new_text, encoding="utf-8")
                st = readme.stat()
                os.utime(readme, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))

                drift = plugin.ensure_directory_freshness(force=True)
                self.assertTrue(drift["drift_detected"])
                self.assertTrue(drift["rescanned"])
                self.assertIn(str(alpha.resolve()), drift["modified_dirs"])

                # Refreshed summary now reflects the out-of-band README edit
                loc = plugin.locate_directories("OAuth2 PKCE", check_drift=False)
                self.assertTrue(loc["matches"])
                self.assertEqual(loc["matches"][0]["name"], "alpha-api")

    def test_out_of_band_deletion_purges_graph_and_flags_stale_paths_on_query(self) -> None:
        """T3: Deleting a directory outside the Agent purges it and flags stale_paths on historical hits."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _ws, alpha = self._create_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                auth_dir = alpha / "src" / "auth"
                auth_resolved = str(auth_dir.resolve())
                self.assertIsNotNone(plugin.container.directory_store.get_by_path(auth_resolved))

                # Delete auth directory completely outside the Agent
                shutil.rmtree(auth_dir)

                drift = plugin.ensure_directory_freshness(force=True)
                self.assertTrue(drift["drift_detected"])
                self.assertTrue(drift["rescanned"])
                self.assertIn(auth_resolved, drift["removed_dirs"])
                d_after = plugin.container.directory_store.get_by_path(auth_resolved)
                self.assertTrue(d_after is None or not d_after.exists)
                if d_after is not None:
                    self.assertIsNone(plugin.container.graph_store.get_node(d_after.dir_id))

                # Historical event referencing the deleted path now carries stale_paths warning
                qres = plugin.query("令牌桶限流 JWT 鉴权")
                event_hits = [h for h in qres.hits if h.node_type == "event"]
                self.assertTrue(event_hits)
                self.assertTrue(
                    any(auth_resolved.lower() in sp.lower() for sp in event_hits[0].stale_paths),
                    f"Expected deleted path in stale_paths, got {event_hits[0].stale_paths}",
                )

    def test_ttl_throttling_skips_redundant_checks(self) -> None:
        """T4: Rapid consecutive drift checks within TTL return skipped_ttl=True in <1ms."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _ws, _alpha = self._create_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                d1 = plugin.ensure_directory_freshness(ttl_seconds=10.0, force=False)
                self.assertTrue(d1["skipped_ttl"])
                self.assertFalse(d1["drift_detected"])

                d2 = plugin.ensure_directory_freshness(ttl_seconds=10.0, force=True)
                self.assertTrue(d2["checked"])
                self.assertFalse(d2["drift_detected"])

                d3 = plugin.ensure_directory_freshness(ttl_seconds=10.0, force=False)
                self.assertTrue(d3["skipped_ttl"])

    def test_compact_directory_tree_historical_locate_and_transports(self) -> None:
        """T5 & T6: Tree-as-a-Map formatting, historical-task directory lookup, HTTP & MCP endpoints."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _ws, alpha = self._create_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()

                # Historical task lookup ("令牌桶限流") locates src/auth via L2 event linkage
                loc_hist = plugin.locate_directories("令牌桶限流", check_drift=False)
                self.assertTrue(loc_hist["matches"])
                self.assertEqual(loc_hist["matches"][0]["name"], "auth")
                self.assertTrue(loc_hist["matches"][0]["related_events"])

                # Compact tree respects max_depth & renders role tags and files
                tree = plugin.build_directory_tree(target="alpha-api", max_depth=1, include_files=True, check_drift=False)
                self.assertTrue(tree["truncated"])
                self.assertIn("alpha-api/", tree["tree_text"])
                self.assertIn("[tests]", tree["tree_text"])
                self.assertIn("test_auth.py", tree["tree_text"])

                # MCP tools
                mcp = StdioMCPServer(plugin)
                tools_resp = mcp.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
                assert tools_resp is not None
                names = {t["name"] for t in tools_resp["result"]["tools"]}
                self.assertIn("memory_locate_dir", names)
                self.assertIn("memory_dir_tree", names)

                mcp_loc = mcp.handle_message(
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "memory_locate_dir", "arguments": {"query": "BetaIme"}}}
                )
                assert mcp_loc is not None
                loc_data = json.loads(mcp_loc["result"]["content"][0]["text"])
                self.assertEqual(loc_data["matches"][0]["name"], "beta-ime")

                # HTTP Daemon endpoints
                daemon = LocalHTTPDaemon(plugin, host="127.0.0.1", port=0)
                host, port = daemon.start(background=True)
                base = f"http://{host}:{port}"
                try:
                    with urllib.request.urlopen(f"{base}/directories/locate?q=jwt_handler", timeout=5) as r:
                        hd = json.loads(r.read().decode("utf-8"))
                        self.assertEqual(hd["matches"][0]["name"], "auth")

                    with urllib.request.urlopen(f"{base}/directories/tree?target=beta-ime&max_depth=2", timeout=5) as r:
                        ht = json.loads(r.read().decode("utf-8"))
                        self.assertIn("beta-ime/", ht["tree_text"])
                        self.assertIn("BetaIme.cpp", ht["tree_text"])

                    req = urllib.request.Request(
                        f"{base}/directories/check-drift",
                        data=b'{"force":true}',
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as r:
                        cd = json.loads(r.read().decode("utf-8"))
                        self.assertTrue(cd["checked"])
                        self.assertFalse(cd["drift_detected"])
                finally:
                    daemon.stop()

    def test_file_header_briefs_persisted_and_non_contradictory_cold_start_policy(self) -> None:
        import zipfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "workspace"
            ws.mkdir()
            (ws / "decode-session.mjs").write_text(
                "// Decode a DSH session log: concatenated zstd frames.\nimport fs from 'node:fs';\n",
                encoding="utf-8",
            )
            (ws / "trajectory.md").write_text(
                "# Session trajectory: demo\n- preset: standard\n",
                encoding="utf-8",
            )
            (ws / "decompress.py").write_text(
                'import os\nTARGET = "session-abc.jsonl.zstd"\n',
                encoding="utf-8",
            )
            (ws / "driver-backup.reg").write_text(
                'Windows Registry Editor Version 5.00\n\n'
                '[HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Services\\bhound7]\n'
                '"DisplayName"="Bus Hound Filter Driver"\n',
                encoding="utf-8",
            )
            with zipfile.ZipFile(ws / "video-mode.dshpreset", "w") as zf:
                zf.writestr("manifest.json", json.dumps({"name": "Video Production EN", "description": "English video preset"}))

            raw = root / "raw"
            raw.mkdir()
            data = root / "data"
            cfg = MemGraphConfig(
                raw_memory_dir=str(raw),
                plugin_data_dir=str(data),
                directory=DirectoryConfig(watch_roots=[str(ws)]),
            )
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync(force=True)
                ws_dirs = plugin.list_workspace_directories()
                self.assertTrue(ws_dirs)
                briefs = ws_dirs[0]["file_briefs"]
                self.assertIn("Decode a DSH session log", briefs.get("decode-session.mjs", ""))
                self.assertIn("Session trajectory: demo", briefs.get("trajectory.md", ""))
                self.assertIn("session-abc.jsonl.zstd", briefs.get("decompress.py", ""))
                self.assertIn("Bus Hound Filter Driver", briefs.get("driver-backup.reg", ""))
                self.assertIn("Video Production EN", briefs.get("video-mode.dshpreset", ""))

                # Cold start WITH workspace inventory must NOT emit contradictory glob/read coverage_warning
                cov = plugin.get_coverage_summary()
                self.assertTrue(cov["is_cold_start"])
                self.assertTrue(cov["has_workspace_inventory"])
                self.assertIsNone(cov["coverage_warning"])
                self.assertTrue(cov["coverage_note"])

                # Semantic locator should also match on file_briefs content
                loc = plugin.locate_directories("Bus Hound", check_drift=False)
                self.assertTrue(loc["matches"])
                self.assertEqual(loc["matches"][0]["name"], "workspace")

    def test_uuid_and_session_ids_do_not_trigger_false_date_extraction(self) -> None:
        from datetime import date
        from dsh_memgraph.retrieval.grounding import extract_target_days

        ref = date(2026, 12, 29)
        q_uuid = "对比dsh的session-dcf51edc-8e1e-4d82-9ac4-35320b25fd9c和session-5e4f1851-b1d4-4115-9ec2-1fab85923fcc会话"
        self.assertEqual(extract_target_days(q_uuid, reference_day=ref), [])
        self.assertEqual(extract_target_days("分析 session-213e95b4-0a8b-40fd-a5b2-739356f34664", reference_day=ref), [])
        # Genuine short MM-DD and ISO dates still work
        self.assertEqual(extract_target_days("12-28 做了什么", reference_day=ref), ["2026-12-28"])
        self.assertEqual(extract_target_days("2026-12-28 做了什么", reference_day=ref), ["2026-12-28"])


if __name__ == "__main__":
    unittest.main()
