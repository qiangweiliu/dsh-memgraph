"""Comprehensive tests for mid-conversation interruption handling across L1, L2, L4, HTTP, and MCP."""

from __future__ import annotations

import io
import json
import queue
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterator

from dsh_memgraph import (
    CancellationToken,
    DirectoryConfig,
    DshMemGraphPlugin,
    MemGraphConfig,
    OperationCancelledError,
)
from dsh_memgraph.domain.models import EdgeType, GraphNode, NodeType, TemporalGraphEdge
from dsh_memgraph.transport.daemon import LocalHTTPDaemon
from dsh_memgraph.transport.mcp_server import StdioMCPServer


class _QueueTextStream:
    """Thread-safe iterable text stream simulating live MCP stdio input."""

    def __init__(self) -> None:
        self._q: queue.Queue[str | None] = queue.Queue()

    def push(self, obj: dict) -> None:
        self._q.put(json.dumps(obj, ensure_ascii=False) + "\n")

    def close(self) -> None:
        self._q.put(None)

    def __iter__(self) -> Iterator[str]:
        while True:
            item = self._q.get()
            if item is None:
                break
            yield item


class TestInterruptionHandling(unittest.TestCase):
    def _create_two_day_fixture(self, root: Path) -> tuple[MemGraphConfig, Path, Path, Path]:
        ws = root / "workspaces"
        alpha = ws / "alpha-api"
        (alpha / "src").mkdir(parents=True)
        (alpha / "pyproject.toml").write_text("[project]\nname='alpha-api'\n", encoding="utf-8")

        raw = root / "raw"
        raw.mkdir()
        day1 = raw / "2026-12-25.jsonl"
        day2 = raw / "2026-12-26.jsonl"
        day1.write_text(
            json.dumps(
                {
                    "id": "d1-e1",
                    "timestamp": "2026-12-25T10:00:00",
                    "session_id": "s1",
                    "cwd": str((alpha / "src").resolve()),
                    "tags": ["Redis", "Cache"],
                    "content": "完成 alpha-api Redis 缓存接入与热点 Key 监控。",
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        day2.write_text(
            json.dumps(
                {
                    "id": "d2-e1",
                    "timestamp": "2026-12-26T14:00:00",
                    "session_id": "s2",
                    "cwd": str((alpha / "src").resolve()),
                    "tags": ["JWT", "Auth"],
                    "content": "完成 alpha-api JWT 鉴权模块与刷新令牌改造。",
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
        return cfg, alpha, day1, day2

    def test_query_read_channel_immediate_abort_at_any_stage(self) -> None:
        """L4 read channel aborts immediately on cancel with zero side effects and skips remaining stages."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, alpha, _, _ = self._create_two_day_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                token = CancellationToken()

                orig_ppr = plugin.container.retrieval.ppr_arm.recall_local
                fts_called = False
                orig_fts = plugin.container.retrieval.fts_arm.recall

                def _ppr_then_cancel(*args, **kwargs):
                    res = orig_ppr(*args, **kwargs)
                    token.cancel("user_hit_stop")
                    return res

                def _fts_spy(*args, **kwargs):
                    nonlocal fts_called
                    fts_called = True
                    return orig_fts(*args, **kwargs)

                plugin.container.retrieval.ppr_arm.recall_local = _ppr_then_cancel  # type: ignore[method-assign]
                plugin.container.retrieval.fts_arm.recall = _fts_spy  # type: ignore[method-assign]

                with self.assertRaises(OperationCancelledError) as ctx:
                    plugin.query("Redis 缓存", cwd=str(alpha / "src"), cancel_token=token, force_strategy="local")

                self.assertEqual(ctx.exception.policy, "immediate_abort")
                self.assertEqual(ctx.exception.stage, "q_arm_fts")
                self.assertFalse(fts_called, "FTS5 arm must not execute after cancellation")

                runs = [r for r in plugin.list_execution_runs() if r["pipeline"] == "query"]
                self.assertTrue(runs)
                latest = runs[0]
                self.assertEqual(latest["status"], "cancelled")
                self.assertEqual(latest["stages"]["q_arm_ppr"]["state"], "done")
                self.assertEqual(latest["stages"]["q_arm_fts"]["state"], "cancelled")
                self.assertEqual(latest["stages"]["q_fusion"]["state"], "skipped")
                self.assertEqual(latest["stages"]["q_output"]["state"], "skipped")

    def test_sync_interrupted_during_l1_extraction_preserves_watermark_and_recovers(self) -> None:
        """Interrupting L1A summarization before completion preserves watermarks so next sync recovers 100%."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _, day1, day2 = self._create_two_day_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                token = CancellationToken()
                orig_extract = plugin.container.summarization.extractor.extract_day
                extracted_days: list[str] = []

                def _extract_and_cancel_after_day1(day: str, records):
                    extracted_days.append(day)
                    res = orig_extract(day, records)
                    if day == "2026-12-25":
                        token.cancel("chat_interrupted_during_llm_extract")
                    return res

                plugin.container.summarization.extractor.extract_day = _extract_and_cancel_after_day1  # type: ignore[method-assign]

                with self.assertRaises(OperationCancelledError) as ctx:
                    plugin.sync(cancel_token=token)

                self.assertEqual(ctx.exception.policy, "watermark_preserved")
                self.assertEqual(extracted_days, ["2026-12-25"])
                # Neither watermark should have been committed yet
                self.assertIsNone(plugin.container.summary_store.get_watermark(str(day1.resolve())))
                self.assertIsNone(plugin.container.summary_store.get_watermark(str(day2.resolve())))

                # Restore normal extractor and re-run sync -> must recover both days completely
                plugin.container.summarization.extractor.extract_day = orig_extract  # type: ignore[method-assign]
                report = plugin.sync()
                self.assertEqual(sorted(report["summarization"]["days_updated"]), ["2026-12-25", "2026-12-26"])
                self.assertIsNotNone(plugin.container.graph_store.get_node("day:2026-12-25"))
                self.assertIsNotNone(plugin.container.graph_store.get_node("day:2026-12-26"))
                self.assertIsNotNone(plugin.container.summary_store.get_watermark(str(day1.resolve())))
                self.assertIsNotNone(plugin.container.summary_store.get_watermark(str(day2.resolve())))

    def test_sync_interrupted_inside_l2a_graph_critical_section_commits_day_atomically(self) -> None:
        """Cancelling mid-day inside L2A shields the current day's atomic commit and stops cleanly before Day 2."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _, day1, day2 = self._create_two_day_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                token = CancellationToken()
                orig_link = plugin.container.delta_builder._link_shared_entities
                calls = 0

                def _link_and_cancel(touched, now):
                    nonlocal calls
                    calls += 1
                    # Fire cancel INSIDE the shielded atomic transaction of Day 1
                    if calls == 1:
                        token.cancel("cancelled_inside_day1_commit")
                    return orig_link(touched, now)

                plugin.container.delta_builder._link_shared_entities = _link_and_cancel  # type: ignore[method-assign]

                with self.assertRaises(OperationCancelledError) as ctx:
                    plugin.sync(cancel_token=token)

                self.assertEqual(ctx.exception.policy, "atomic_shield_boundary")
                self.assertEqual(ctx.exception.partial_result, {"days_committed": ["2026-12-25"]})

                # Day 1 committed atomically (node + OCCURRED_ON edge + FTS5 doc all intact)
                self.assertIsNotNone(plugin.container.graph_store.get_node("day:2026-12-25"))
                day1_events = plugin.container.graph_store.list_nodes(node_type=NodeType.EVENT, day="2026-12-25")
                self.assertEqual(len(day1_events), 1)
                day1_edges = plugin.container.graph_store.list_edges(
                    node_id=day1_events[0].node_id, edge_type=EdgeType.OCCURRED_ON
                )
                self.assertEqual(len(day1_edges), 1)
                fts_hits = plugin.container.search_index.search_lexical("Redis", top_k=5)
                self.assertTrue(any(h.node_id == day1_events[0].node_id for h in fts_hits))

                # Day 2 did NOT start yet, and watermarks are still un-advanced
                self.assertIsNone(plugin.container.graph_store.get_node("day:2026-12-26"))
                self.assertIsNone(plugin.container.summary_store.get_watermark(str(day2.resolve())))

                # Re-running sync completes Day 2 idempotently
                plugin.container.delta_builder._link_shared_entities = orig_link  # type: ignore[method-assign]
                plugin.sync()
                self.assertIsNotNone(plugin.container.graph_store.get_node("day:2026-12-26"))
                self.assertIsNotNone(plugin.container.summary_store.get_watermark(str(day2.resolve())))

    def test_consolidate_interrupted_at_checkpoint_preserves_completed_stage_and_releases_lock(self) -> None:
        """L2C consolidation pauses at stage checkpoints, keeps completed entity merges, and releases write_lock."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _, _, _ = self._create_two_day_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                # Insert an obvious duplicate entity pair so c_entity performs real work
                plugin.container.graph_store.upsert_node(
                    GraphNode(node_id="ent:dup_a", node_type=NodeType.ENTITY, label="Valkey", aliases=["Valkey"])
                )
                plugin.container.graph_store.upsert_node(
                    GraphNode(node_id="ent:dup_b", node_type=NodeType.ENTITY, label="valkey ", aliases=["valkey"])
                )

                token = CancellationToken()
                orig_update = plugin.container.trace_hub.update_stage

                def _cancel_after_entity(run_id, stage_id, state, summary="", metrics=None):
                    orig_update(run_id, stage_id, state, summary=summary, metrics=metrics)
                    if stage_id == "c_entity" and state.value == "done":
                        token.cancel("abort_after_checkpoint_1")

                plugin.container.trace_hub.update_stage = _cancel_after_entity  # type: ignore[method-assign]
                try:
                    with self.assertRaises(OperationCancelledError) as ctx:
                        plugin.consolidate(cancel_token=token)
                finally:
                    plugin.container.trace_hub.update_stage = orig_update  # type: ignore[method-assign]

                self.assertEqual(ctx.exception.policy, "checkpoint_paused")
                self.assertEqual(ctx.exception.stage, "c_community")
                assert ctx.exception.partial_result is not None
                self.assertEqual(ctx.exception.partial_result["completed_stages"], ["c_entity"])

                runs = [r for r in plugin.list_execution_runs() if r["pipeline"] == "consolidate"]
                self.assertEqual(runs[0]["status"], "cancelled")
                self.assertEqual(runs[0]["stages"]["c_entity"]["state"], "done")
                self.assertEqual(runs[0]["stages"]["c_community"]["state"], "cancelled")
                self.assertEqual(runs[0]["stages"]["c_decay"]["state"], "skipped")

                # Verify write_lock is fully released by running sync from another thread
                other_done = threading.Event()

                def _other_thread() -> None:
                    plugin.sync()
                    other_done.set()

                t = threading.Thread(target=_other_thread, daemon=True)
                t.start()
                self.assertTrue(other_done.wait(timeout=3.0), "write_lock was not released after cancellation")

    def test_http_daemon_cancel_endpoint_and_sse_cancelled_status(self) -> None:
        """POST /cancel aborts an in-flight HTTP /query immediately (HTTP 499) and broadcasts SSE cancelled state."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, alpha, _, _ = self._create_two_day_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                daemon = LocalHTTPDaemon(plugin, host="127.0.0.1", port=0)
                host, port = daemon.start(background=True)
                base = f"http://{host}:{port}"
                try:
                    run_started = threading.Event()
                    run_finished_status: list[str] = []

                    def _sse_watcher() -> None:
                        with urllib.request.urlopen(f"{base}/events?session_id=s-cancel", timeout=8) as resp:
                            for raw_line in resp:
                                line = raw_line.decode("utf-8").strip()
                                if not line.startswith("data: "):
                                    continue
                                msg = json.loads(line[6:])
                                if msg.get("event") == "run_started":
                                    run_started.set()
                                elif msg.get("event") == "run_finished":
                                    run_finished_status.append(msg["run"]["status"])
                                    break

                    sse_thread = threading.Thread(target=_sse_watcher, daemon=True)
                    sse_thread.start()
                    time.sleep(0.1)

                    http_result: dict[str, object] = {}

                    def _slow_query() -> None:
                        req = urllib.request.Request(
                            f"{base}/query",
                            data=json.dumps(
                                {
                                    "query": "Redis 缓存",
                                    "cwd": str(alpha / "src"),
                                    "session_id": "s-cancel",
                                    "request_id": "req-http-cancel-1",
                                    "step_delay_ms": 500,
                                }
                            ).encode("utf-8"),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        try:
                            with urllib.request.urlopen(req, timeout=8) as resp:
                                http_result["code"] = resp.status
                        except urllib.error.HTTPError as exc:
                            http_result["code"] = exc.code
                            http_result["body"] = json.loads(exc.read().decode("utf-8"))
                            exc.close()

                    q_thread = threading.Thread(target=_slow_query, daemon=True)
                    t0 = time.perf_counter()
                    q_thread.start()
                    self.assertTrue(run_started.wait(timeout=3.0), "Query did not start in time")

                    cancel_req = urllib.request.Request(
                        f"{base}/cancel",
                        data=json.dumps({"request_id": "req-http-cancel-1", "reason": "user_stopped_chat"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(cancel_req, timeout=3) as r:
                        cancel_resp = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(cancel_resp["count"], 1)

                    q_thread.join(timeout=3.0)
                    sse_thread.join(timeout=3.0)
                    elapsed = time.perf_counter() - t0

                    self.assertEqual(http_result.get("code"), 499)
                    body = http_result.get("body")
                    assert isinstance(body, dict)
                    self.assertTrue(body["cancelled"])
                    self.assertEqual(body["policy"], "immediate_abort")
                    self.assertEqual(run_finished_status, ["cancelled"])
                    self.assertLess(elapsed, 2.0, "Interruptible pacing delay should exit immediately on cancel")
                finally:
                    daemon.stop()

    def test_mcp_notifications_cancelled_spec_and_daemon_proxy(self) -> None:
        """MCP `notifications/cancelled` interrupts in-flight proxied tool call and suppresses stale response."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg, alpha, _, _ = self._create_two_day_fixture(Path(tmp))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                daemon = LocalHTTPDaemon(plugin, host="127.0.0.1", port=0)
                host, port = daemon.start(background=True)
                base = f"http://{host}:{port}"
                try:
                    mcp = StdioMCPServer(daemon_url=base, default_session_id="mcp-cancel-sess")

                    # 1. Unknown requestId cancellation must be silently ignored (returns None)
                    self.assertIsNone(
                        mcp.handle_message(
                            {
                                "jsonrpc": "2.0",
                                "method": "notifications/cancelled",
                                "params": {"requestId": "non-existent-999", "reason": "late"},
                            }
                        )
                    )

                    # 2. Live stdio stream: start slow query (id=42), send notifications/cancelled (requestId=42)
                    in_stream = _QueueTextStream()
                    out_stream = io.StringIO()
                    server_thread = threading.Thread(
                        target=mcp.serve_forever,
                        args=(in_stream, out_stream),
                        daemon=True,
                    )
                    server_thread.start()

                    in_stream.push(
                        {
                            "jsonrpc": "2.0",
                            "id": 42,
                            "method": "tools/call",
                            "params": {
                                "name": "memory_query",
                                "arguments": {
                                    "query": "Redis 缓存",
                                    "cwd": str(alpha / "src"),
                                    "step_delay_ms": 500,
                                },
                            },
                        }
                    )
                    # Wait briefly until daemon registers the active run
                    deadline = time.perf_counter() + 3.0
                    while time.perf_counter() < deadline:
                        st = plugin.get_execution_status(session_id="mcp-cancel-sess")
                        if st["busy"]:
                            break
                        time.sleep(0.02)

                    in_stream.push(
                        {
                            "jsonrpc": "2.0",
                            "method": "notifications/cancelled",
                            "params": {"requestId": 42, "reason": "dsh_user_aborted"},
                        }
                    )
                    # Follow up with a normal ping (id=43) to confirm server remains healthy
                    in_stream.push({"jsonrpc": "2.0", "id": 43, "method": "ping"})
                    time.sleep(0.3)
                    in_stream.close()
                    server_thread.join(timeout=4.0)

                    responses = [json.loads(line) for line in out_stream.getvalue().splitlines() if line.strip()]
                    resp_ids = [r.get("id") for r in responses]
                    self.assertNotIn(42, resp_ids, "Cancelled MCP request must not emit a response")
                    self.assertIn(43, resp_ids, "Subsequent MCP requests must continue working")

                    runs = plugin.list_execution_runs(session_id="mcp-cancel-sess")
                    self.assertTrue(runs)
                    self.assertEqual(runs[0]["status"], "cancelled")
                finally:
                    daemon.stop()


if __name__ == "__main__":
    unittest.main()
