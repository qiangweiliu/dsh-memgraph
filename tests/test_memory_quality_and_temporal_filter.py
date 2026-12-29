"""Tests for L1A Write Gate (anti-pollution, meta-query exclusion, dedup) & L4 strict temporal filtering."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from dsh_memgraph import DirectoryConfig, DshMemGraphPlugin, MemGraphConfig
from dsh_memgraph.domain.config import EmbeddingConfig
from dsh_memgraph.adapters.raw_memory.local_files import LocalFileMemoryAdapter
from dsh_memgraph.domain.models import EdgeType, GraphNode, NodeType, RawMemoryRecord, TemporalGraphEdge
from dsh_memgraph.graph.consolidation.decay import apply_edge_decay_and_archive
from dsh_memgraph.ingestion.summarization.extractors import classify_source_origin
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

    def test_source_origin_classification_and_anti_self_reference_gate(self) -> None:
        user_rec = RawMemoryRecord(
            record_id="u1",
            timestamp="2026-12-28T10:00:00",
            day="2026-12-28",
            role="user",
            content="实现数据库读写分离",
            source_path="s.jsonl",
        )
        tool_rec = RawMemoryRecord(
            record_id="t1",
            timestamp="2026-12-28T10:01:00",
            day="2026-12-28",
            role="tool",
            content="[tool:bash] pytest passed 42 tests",
            source_path="s.jsonl",
        )
        asst_rec = RawMemoryRecord(
            record_id="a1",
            timestamp="2026-12-28T10:02:00",
            day="2026-12-28",
            role="assistant",
            content="我猜测可以顺便重构一下模块布局。",
            source_path="s.jsonl",
        )
        self.assertEqual(classify_source_origin([user_rec, asst_rec]), "user_fact")
        self.assertEqual(classify_source_origin([tool_rec]), "tool_log")
        self.assertEqual(classify_source_origin([asst_rec]), "agent_output")
        # Guardrail: LLM requesting 'user_fact' when no user record exists MUST be downgraded
        self.assertEqual(classify_source_origin([asst_rec], requested="user_fact"), "agent_output")
        self.assertEqual(classify_source_origin([tool_rec], requested="user_fact"), "tool_log")

        # Write gate must reject self-referential meta-memory critique / echo chains
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            records = [
                {
                    "id": "self-ref-1",
                    "timestamp": "2026-12-28T16:00:00",
                    "session_id": "s-meta-critique",
                    "role": "user",
                    "content": "记忆图谱插件有什么负面作用？是否存在自引用链和关于记忆的元记忆？",
                },
                {
                    "id": "self-ref-2",
                    "timestamp": "2026-12-28T16:00:10",
                    "session_id": "s-meta-critique",
                    "role": "assistant",
                    "content": "存在检索信噪比下降、自引用链以及确认偏误风险。[id=evt:2026-12-28:1234]",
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
                self.assertTrue(day is None or len(day.events) == 0)

    def test_noisy_inspection_tool_dumps_are_filtered_out_while_errors_and_writes_remain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "raw"
            raw.mkdir()
            # Simulate DSH v4 jsonl entries with read-only inspection tool vs error vs mutating tool
            v4_lines = [
                json.dumps(
                    {
                        "type": "session",
                        "id": "sess-v4-tools",
                        "time": "2026-12-28T12:00:00Z",
                        "cwd": str(Path(tmp)),
                    }
                ),
                json.dumps(
                    {
                        "type": "tool/result",
                        "time": "2026-12-28T12:00:01Z",
                        "data": {
                            "toolName": "grep",
                            "isError": False,
                            "output": "line1: foo\nline2: bar\nline3: baz",
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "tool/result",
                        "time": "2026-12-28T12:00:02Z",
                        "data": {
                            "toolName": "read_file",
                            "isError": False,
                            "output": "def helper(): pass",
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "tool/result",
                        "time": "2026-12-28T12:00:03Z",
                        "data": {
                            "toolName": "read_file",
                            "isError": True,
                            "output": "PermissionError: cannot read /etc/shadow",
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "tool/result",
                        "time": "2026-12-28T12:00:04Z",
                        "data": {
                            "toolName": "bash",
                            "isError": False,
                            "output": "pytest completed: 18 passed",
                        },
                    }
                ),
            ]
            (raw / "session.v4.jsonl").write_text("\n".join(v4_lines) + "\n", encoding="utf-8")
            adapter = LocalFileMemoryAdapter(raw)
            recs = list(adapter.read_records(raw / "session.v4.jsonl"))
            contents = [r.content for r in recs]
            self.assertEqual(len(recs), 2)
            self.assertFalse(any("grep" in c for c in contents))
            self.assertTrue(any("read_file -> ERROR" in c and "PermissionError" in c for c in contents))
            self.assertTrue(any("bash -> OK" in c and "18 passed" in c for c in contents))

    def test_retrieval_source_weighting_and_fast_agent_decay_and_cutoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            today = date.today()
            old_day = (today - timedelta(days=20)).isoformat()
            recent_day = today.isoformat()

            cfg = MemGraphConfig(raw_memory_dir=str(raw), plugin_data_dir=str(root / "derived"))
            with DshMemGraphPlugin(cfg) as plugin:
                gstore = plugin.container.graph_store
                sidx = plugin.container.search_index

                # Insert identical-topic nodes with different source_origin & age
                n_user = GraphNode(
                    node_id="evt:user_fact:1",
                    node_type=NodeType.EVENT,
                    label="量化回测引擎内存泄漏排查",
                    day=recent_day,
                    properties={
                        "summary": "量化回测引擎内存泄漏排查并定位到缓存未释放",
                        "importance": 0.8,
                        "source_origin": "user_fact",
                        "event_kind": "task",
                        "confidence": 0.9,
                    },
                )
                n_agent_recent = GraphNode(
                    node_id="evt:agent_output:recent",
                    node_type=NodeType.EVENT,
                    label="量化回测引擎内存泄漏排查",
                    day=recent_day,
                    properties={
                        "summary": "量化回测引擎内存泄漏排查并定位到缓存未释放",
                        "importance": 0.8,
                        "source_origin": "agent_output",
                        "event_kind": "discussion",
                        "confidence": 0.65,
                    },
                )
                n_agent_old = GraphNode(
                    node_id="evt:agent_output:old",
                    node_type=NodeType.EVENT,
                    label="量化回测引擎内存泄漏排查",
                    day=old_day,
                    properties={
                        "summary": "量化回测引擎内存泄漏排查并定位到缓存未释放",
                        "importance": 0.8,
                        "source_origin": "agent_output",
                        "event_kind": "discussion",
                        "confidence": 0.65,
                    },
                )
                n_agent_low = GraphNode(
                    node_id="evt:agent_output:low",
                    node_type=NodeType.EVENT,
                    label="量化回测引擎内存泄漏排查",
                    day=recent_day,
                    properties={
                        "summary": "量化回测引擎内存泄漏排查并定位到缓存未释放",
                        "importance": 0.8,
                        "source_origin": "agent_output",
                        "event_kind": "discussion",
                        "confidence": 0.35,
                    },
                )
                for n in (n_user, n_agent_recent, n_agent_old, n_agent_low):
                    gstore.upsert_node(n)
                    sidx.upsert_document(
                        node_id=n.node_id,
                        node_type=n.node_type.value,
                        scope="global",
                        project_id=None,
                        day=n.day,
                        title=n.label,
                        body=n.summary_text,
                    )

                res = plugin.query("量化回测引擎内存泄漏排查", top_k=10)
                by_id = {h.node_id: h for h in res.hits}
                self.assertIn("evt:user_fact:1", by_id)
                self.assertIn("evt:agent_output:recent", by_id)
                self.assertIn("evt:agent_output:old", by_id)
                # Low-confidence agent_output (<0.50) must be pruned in open retrieval
                self.assertNotIn("evt:agent_output:low", by_id)
                # Source weighting & fast asymmetric decay ordering: user_fact > recent agent_output > old agent_output
                self.assertGreater(by_id["evt:user_fact:1"].score, by_id["evt:agent_output:recent"].score)
                self.assertGreater(by_id["evt:agent_output:recent"].score, by_id["evt:agent_output:old"].score)
                self.assertEqual(by_id["evt:user_fact:1"].source_origin, "user_fact")
                self.assertEqual(by_id["evt:agent_output:recent"].source_origin, "agent_output")

    def test_consolidation_asymmetric_agent_decay_and_cross_day_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            cfg = MemGraphConfig(raw_memory_dir=str(raw), plugin_data_dir=str(root / "derived"))
            with DshMemGraphPlugin(cfg) as plugin:
                gstore = plugin.container.graph_store
                sidx = plugin.container.search_index

                ent = GraphNode(
                    node_id="entity:valkey",
                    node_type=NodeType.ENTITY,
                    label="Valkey",
                    properties={"summary": "Valkey cache"},
                )
                n_user = GraphNode(
                    node_id="evt:user:old",
                    node_type=NodeType.EVENT,
                    label="Valkey 集群切换方案",
                    day="2026-11-20",
                    properties={
                        "summary": "用户决定将缓存迁移至 Valkey 集群",
                        "source_origin": "user_fact",
                        "event_kind": "decision",
                        "confidence": 0.9,
                    },
                )
                n_agent_older = GraphNode(
                    node_id="evt:agent:dup_old",
                    node_type=NodeType.EVENT,
                    label="Valkey 连接池参数建议",
                    day="2026-11-20",
                    properties={
                        "summary": "助手建议将 Valkey 最大连接池调整为 128 并开启健康检查",
                        "source_origin": "agent_output",
                        "event_kind": "discussion",
                        "confidence": 0.68,
                    },
                )
                n_agent_newer = GraphNode(
                    node_id="evt:agent:dup_new",
                    node_type=NodeType.EVENT,
                    label="Valkey 连接池参数建议",
                    day="2026-11-25",
                    properties={
                        "summary": "助手建议将 Valkey 最大连接池调整为 128 并开启健康检查",
                        "source_origin": "agent_output",
                        "event_kind": "discussion",
                        "confidence": 0.68,
                    },
                )
                for n in (ent, n_user, n_agent_older, n_agent_newer):
                    gstore.upsert_node(n)
                    sidx.upsert_document(
                        node_id=n.node_id,
                        node_type=n.node_type.value,
                        scope="global",
                        project_id=None,
                        day=n.day,
                        title=n.label,
                        body=n.summary_text,
                    )

                e_user = TemporalGraphEdge(
                    edge_id="edge:user:valkey",
                    source_id=n_user.node_id,
                    target_id=ent.node_id,
                    edge_type=EdgeType.MENTIONS,
                    weight=0.75,
                    valid_at="2026-11-20T00:00:00",
                    properties={"source_origin": "user_fact"},
                )
                e_agent = TemporalGraphEdge(
                    edge_id="edge:agent:valkey",
                    source_id=n_agent_newer.node_id,
                    target_id=ent.node_id,
                    edge_type=EdgeType.MENTIONS,
                    weight=0.75,
                    valid_at="2026-11-25T00:00:00",
                    properties={"source_origin": "agent_output"},
                )
                gstore.upsert_edge(e_user)
                gstore.upsert_edge(e_agent)

                decayed, archived = apply_edge_decay_and_archive(
                    gstore,
                    half_life_days=45.0,
                    archive_weight_threshold=0.15,
                    reference_day=date(2026, 12, 28),
                    search_index=sidx,
                )
                self.assertGreaterEqual(archived, 1)
                self.assertGreaterEqual(decayed, 2)
                # Older cross-day duplicate agent_output must be deleted, newer kept
                self.assertIsNone(gstore.get_node("evt:agent:dup_old"))
                surviving_agent = gstore.get_node("evt:agent:dup_new")
                assert surviving_agent is not None
                # Confidence of 33-day-old agent_output must have decayed substantially below 0.68
                self.assertLess(float(surviving_agent.properties["confidence"]), 0.50)

                # Agent edge decays significantly faster than user_fact edge even though user_fact is older
                edges_by_id = {e.edge_id: e for e in gstore.list_edges(only_valid=False, include_archived=False)}
                self.assertIn("edge:user:valkey", edges_by_id)
                self.assertIn("edge:agent:valkey", edges_by_id)
                self.assertLess(edges_by_id["edge:agent:valkey"].weight, edges_by_id["edge:user:valkey"].weight)

    def test_episode_segmentation_splits_long_session_with_hhmm_timestamps_and_user_titles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            # One single session_id with two distinct time-separated tasks -> MUST split into 2 event episodes
            records = [
                {
                    "id": "ep1-u",
                    "timestamp": "2026-10-15T10:15:00",
                    "session_id": "sess-long",
                    "role": "user",
                    "content": "分析 STM32 单片机链接脚本里 FLASH 与 RAM 内存段分配问题",
                },
                {
                    "id": "ep1-a",
                    "timestamp": "2026-10-15T10:17:00",
                    "session_id": "sess-long",
                    "role": "assistant",
                    "content": "先说结论：我检查了 linker.ld，建议将 .bss 段对齐到 4 字节并扩大堆区。",
                },
                # 3 hours later in the same session -> completely different task
                {
                    "id": "ep2-u",
                    "timestamp": "2026-10-15T15:05:00",
                    "session_id": "sess-long",
                    "role": "user",
                    "content": "排查 Windows 沙箱 ACL 权限诊断脚本的异常退出码问题",
                },
                {
                    "id": "ep2-a",
                    "timestamp": "2026-10-15T15:08:00",
                    "session_id": "sess-long",
                    "role": "assistant",
                    "content": "先说结论：已定位到 icacls 返回非零退出码并修复了 ACL 解析逻辑。",
                },
            ]
            (raw / "2026-10-15.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
                encoding="utf-8",
            )
            cfg = MemGraphConfig(raw_memory_dir=str(raw), plugin_data_dir=str(root / "derived"))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                day = plugin.get_day("2026-10-15")
                assert day is not None
                self.assertEqual(len(day.events), 2, f"Expected 2 episodes, got {[e.title for e in day.events]}")
                by_time = sorted(day.events, key=lambda e: e.occurred_at)
                self.assertTrue(by_time[0].occurred_at.startswith("2026-10-15T10:15"))
                self.assertIn("链接脚本", by_time[0].title)
                self.assertFalse(by_time[0].title.startswith("先说结论"))
                self.assertTrue(by_time[1].occurred_at.startswith("2026-10-15T15:05"))
                self.assertIn("ACL", by_time[1].title)

                # Fuzzy month + topic query MUST hit the right episode with exact occurred_at
                res = plugin.query("十月份聊过的链接脚本", active_day="2026-12-29")
                self.assertTrue(any(h.node_type == "event" and "链接脚本" in h.title for h in res.hits))
                matched = next(h for h in res.hits if h.node_type == "event" and "链接脚本" in h.title)
                self.assertEqual(matched.occurred_at, "2026-10-15T10:15:00")

    def test_fuzzy_month_weekday_temporal_parsing_and_precision(self) -> None:
        # 2026-12-29 is Tuesday (weekday == 1)
        ref = date(2026, 12, 29)
        oct_days = extract_target_days("十月份聊过的那个项目", reference_day=ref)
        self.assertEqual(len(oct_days), 31)
        self.assertEqual(oct_days[0], "2026-10-01")
        self.assertEqual(oct_days[-1], "2026-10-31")

        last_month = extract_target_days("上个月的优化方案", reference_day=ref)
        self.assertEqual(len(last_month), 30)
        self.assertEqual(last_month[0], "2026-11-01")
        self.assertEqual(last_month[-1], "2026-11-30")

        # Specific day in October must NOT expand to all 31 days
        self.assertEqual(extract_target_days("10月15日做了什么", reference_day=ref), ["2026-10-15"])

        # Specific weekday: 上周二 relative to 2026-12-29 (Tue) -> 2026-12-22
        self.assertEqual(extract_target_days("上周二下午3点聊的改动", reference_day=ref), ["2026-12-22"])

    def test_push_context_single_roundtrip_endpoint(self) -> None:
        import urllib.request
        from dsh_memgraph.transport.daemon import LocalHTTPDaemon

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            (raw / "2026-10-15.jsonl").write_text(
                json.dumps(
                    {
                        "id": "pc-1",
                        "timestamp": "2026-10-15T14:30:00",
                        "session_id": "s-pc",
                        "role": "user",
                        "content": "完成 gateway-router 令牌桶限流算法重构",
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            cfg = MemGraphConfig(raw_memory_dir=str(raw), plugin_data_dir=str(root / "derived"))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                daemon = LocalHTTPDaemon(plugin, host="127.0.0.1", port=0)
                daemon.start(background=True)
                try:
                    port = daemon._server.server_address[1]
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/push-context",
                        data=json.dumps({"query": "令牌桶限流"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        self.assertEqual(resp.status, 200)
                        payload = json.loads(resp.read().decode("utf-8"))
                    self.assertIn("query_result", payload)
                    self.assertIn("days_overview", payload)
                    self.assertIn("projects", payload)
                    self.assertIn("preferences", payload)
                    self.assertIn("coverage", payload)
                    self.assertEqual(payload["coverage"]["total_events"], 1)
                    self.assertEqual(payload["coverage"]["earliest_day"], "2026-10-15")
                    hits = payload["query_result"]["hits"]
                    self.assertTrue(any(h.get("occurred_at") == "2026-10-15T14:30:00" for h in hits))
                finally:
                    daemon.stop()

    def test_implicit_preference_and_negative_constraint_auto_capture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            records = [
                {
                    "id": "imp-1",
                    "timestamp": "2026-12-28T10:00:00",
                    "session_id": "s-imp",
                    "role": "user",
                    "content": "帮我排查登录接口缓存失效问题。另外这个方向不对，以后别自动修改生产配置文件！",
                },
                {
                    "id": "imp-2",
                    "timestamp": "2026-12-28T10:02:00",
                    "session_id": "s-imp",
                    "role": "user",
                    "content": "以后请默认使用中文简洁回复。",
                },
            ]
            (raw / "2026-12-28.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
                encoding="utf-8",
            )
            cfg = MemGraphConfig(raw_memory_dir=str(raw), plugin_data_dir=str(root / "derived"))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                prefs = plugin.list_preferences()
                kinds = {p["event_kind"] for p in prefs}
                titles = " ".join(p["title"] for p in prefs)
                self.assertIn("constraint", kinds)
                self.assertIn("preference", kinds)
                self.assertIn("以后别自动修改生产配置文件", titles)
                self.assertIn("中文简洁回复", titles)

    def test_pitfalls_process_steps_and_chat_while_doing_admission(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            records = [
                {
                    "id": "p-1",
                    "timestamp": "2026-12-28T14:00:00",
                    "session_id": "s-proc",
                    "role": "user",
                    "content": "排查网关连接池超时问题，先把超时参数调整为 5000ms 试试",
                },
                {
                    "id": "p-2",
                    "timestamp": "2026-12-28T14:01:00",
                    "session_id": "s-proc",
                    "role": "tool",
                    "content": "[Tool Observation: bash -> ERROR] TimeoutError: upstream pool exhausted on port 18766",
                },
                {
                    "id": "p-3",
                    "timestamp": "2026-12-28T14:03:00",
                    "session_id": "s-proc",
                    "role": "assistant",
                    "content": "排查定位到连接池上限过小导致报错，尝试将最大连接数配置为 64 后验证通过。",
                },
                # Brief "chat-while-doing" intermediate parameter step in a separate session
                {
                    "id": "p-4",
                    "timestamp": "2026-12-28T15:00:00",
                    "session_id": "s-brief",
                    "role": "user",
                    "content": "端口改 18766",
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
                # Both the main troubleshooting episode and the brief param tweak must be admitted
                self.assertEqual(len(day.events), 2)
                main_ev = next(e for e in day.events if "连接池" in e.title or "超时" in e.title)
                self.assertTrue(any("TimeoutError" in pf or "报错" in pf for pf in main_ev.pitfalls))
                self.assertTrue(any("5000ms" in ps or "64" in ps for ps in main_ev.process_steps))

                # Searching by the pitfall error token MUST recall the event with pitfalls & process_steps intact
                res = plugin.query("TimeoutError pool exhausted")
                ev_hits = [h for h in res.hits if h.node_type == "event"]
                self.assertTrue(ev_hits)
                self.assertTrue(any("TimeoutError" in pf for pf in ev_hits[0].pitfalls))
                self.assertTrue(len(ev_hits[0].process_steps) >= 1)

    def test_recall_audit_isolated_from_memory_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            (raw / "2026-12-28.jsonl").write_text(
                json.dumps(
                    {
                        "id": "ra-1",
                        "timestamp": "2026-12-28T11:00:00",
                        "session_id": "s-ra",
                        "role": "user",
                        "content": "完成核心支付链路幂等键改造与压测验证",
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            cfg = MemGraphConfig(raw_memory_dir=str(raw), plugin_data_dir=str(root / "derived"))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                before_events = len(plugin.container.summary_store.list_events())
                plugin.query("支付链路幂等键", session_id="sess-audit-1")
                plugin.query("昨天做了什么", session_id="sess-audit-1", active_day="2026-12-28")
                after_events = len(plugin.container.summary_store.list_events())

                # Queries must NEVER pollute memory_events, yet must be tracked in recall_audit
                self.assertEqual(before_events, after_events)
                audit = plugin.list_recall_audit(limit=10)
                self.assertEqual(len(audit), 2)
                self.assertEqual(audit[0]["query"], "昨天做了什么")
                self.assertEqual(audit[1]["query"], "支付链路幂等键")
                self.assertGreaterEqual(audit[1]["hit_count"], 1)

    def test_portable_bundle_export_and_idempotent_cross_pc_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_a = root / "pc_a_raw"
            raw_a.mkdir()
            raw_b = root / "pc_b_raw"
            raw_b.mkdir()
            bundle_file = root / "portable_bundle.json"

            records = [
                {
                    "id": "xa-1",
                    "timestamp": "2026-11-10T09:30:00",
                    "session_id": "s-xa",
                    "role": "user",
                    "content": "解决单片机 DMA 环形缓冲区溢出报错，将缓冲区大小参数调整为 4096 字节。以后别关闭 DMA 校验。",
                },
            ]
            (raw_a / "2026-11-10.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
                encoding="utf-8",
            )

            cfg_a = MemGraphConfig(raw_memory_dir=str(raw_a), plugin_data_dir=str(root / "pc_a_data"))
            with DshMemGraphPlugin(cfg_a) as plugin_a:
                plugin_a.sync()
                exp = plugin_a.export_portable_bundle(output_path=bundle_file)
                self.assertTrue(exp["ok"])
                self.assertGreaterEqual(exp["total_events"], 1)

            cfg_b = MemGraphConfig(raw_memory_dir=str(raw_b), plugin_data_dir=str(root / "pc_b_data"))
            with DshMemGraphPlugin(cfg_b) as plugin_b:
                imp1 = plugin_b.import_portable_bundle(bundle_file)
                self.assertTrue(imp1["ok"])
                self.assertGreaterEqual(imp1["events_imported"], 1)
                self.assertEqual(imp1["duplicates_skipped"], 0)

                # Re-importing the exact same bundle must be 100% idempotent
                imp2 = plugin_b.import_portable_bundle(bundle_file)
                self.assertEqual(imp2["events_imported"], 0)
                self.assertEqual(imp2["duplicates_skipped"], imp1["events_imported"])

                # New PC B must immediately recall the imported event, pitfalls, process_steps, and constraint!
                res_b = plugin_b.query("DMA 环形缓冲区 4096")
                self.assertTrue(any(h.node_type == "event" and "DMA" in h.title for h in res_b.hits))
                prefs_b = plugin_b.list_preferences()
                self.assertTrue(any("DMA 校验" in p["title"] for p in prefs_b))

    def test_deny_first_write_gate_blocks_pc_retrospective_meta_queries_and_echoes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            records = [
                {
                    "id": "m-pc-1",
                    "timestamp": "2026-12-29T09:40:00",
                    "session_id": "s-meta-pc",
                    "role": "user",
                    "content": "在这个pc上做过什么",
                },
                {
                    "id": "m-pc-2",
                    "timestamp": "2026-12-29T09:40:02",
                    "session_id": "s-meta-pc",
                    "role": "tool",
                    "content": "[Tool Observation: memory_days -> OK] 2026-10-15 ~ 2026-11-19",
                },
                {
                    "id": "m-pc-3",
                    "timestamp": "2026-12-29T09:40:05",
                    "session_id": "s-meta-pc",
                    "role": "assistant",
                    "content": "根据本机图谱（2026-10 ~ 12），我在 C:\\Users\\PANTUM\\.dsh\\sessions 里查到了 5 项工作。",
                },
                {
                    "id": "m-eval-1",
                    "timestamp": "2026-12-29T09:45:00",
                    "session_id": "s-meta-eval",
                    "role": "user",
                    "content": "在当前pc上做过那些工作",
                },
                {
                    "id": "m-eval-2",
                    "timestamp": "2026-12-29T09:45:10",
                    "session_id": "s-meta-eval",
                    "role": "user",
                    "content": "当前的记忆图谱插件对你有什么正面负面作用吗",
                },
                {
                    "id": "m-echo-only",
                    "timestamp": "2026-12-29T09:50:00",
                    "session_id": "s-echo",
                    "role": "assistant",
                    "content": "根据记忆图谱，昨天没有查到实质性任务记录，当天只有 9 条记录，已被写门控自动过滤。",
                },
            ]
            (raw / "2026-12-29.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
                encoding="utf-8",
            )
            cfg = MemGraphConfig(raw_memory_dir=str(raw), plugin_data_dir=str(root / "derived"))
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                day = plugin.get_day("2026-12-29")
                self.assertTrue(day is None or len(day.events) == 0, f"Leaked meta events: {day.events if day else []}")

    def test_entity_and_fact_claim_denoising(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            records = [
                {
                    "id": "dn-1",
                    "timestamp": "2026-12-28T11:00:00",
                    "session_id": "s-dn",
                    "role": "user",
                    "content": "Let `ImeHint.exe` fix `,` and `L80`. Now loop uses PeekMessage and build uses token-based. gateway-svc uses Valkey.",
                },
                {
                    "id": "dn-2",
                    "timestamp": "2026-12-28T11:01:00",
                    "session_id": "s-dn",
                    "role": "assistant",
                    "content": "Now `ImeHint.exe` updated at `L66`, confirmed gateway-svc uses Valkey.",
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
                assert day is not None and len(day.events) == 1
                ev = day.events[0]
                ent_low = {e.lower() for e in ev.entities}
                self.assertIn("imehint.exe", ent_low)
                for bad in (",", "", "let", "now", "l80", "l66", "loop", "build"):
                    self.assertNotIn(bad, ent_low)
                claim_pairs = {(c.subject.lower(), c.obj.lower()) for c in ev.fact_claims}
                self.assertIn(("gateway-svc", "valkey"), claim_pairs)
                self.assertNotIn(("loop", "peekmessage"), claim_pairs)
                self.assertNotIn(("build", "token-based"), claim_pairs)

    def test_local_hashing_vector_arm_cross_lingual_recall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            raw.mkdir()
            records = [
                {
                    "id": "vec-1",
                    "timestamp": "2026-10-19T16:30:00",
                    "session_id": "s-mem",
                    "role": "user",
                    "content": "分析当前电脑内存占用异常高的原因，定位到非分页池泄漏",
                },
                {
                    "id": "vec-2",
                    "timestamp": "2026-10-15T14:43:00",
                    "session_id": "s-ld",
                    "role": "user",
                    "content": "分析单片机链接脚本如何实现以及内存段划分",
                },
            ]
            (raw / "2026-10-19.jsonl").write_text(json.dumps(records[0], ensure_ascii=False) + "\n", encoding="utf-8")
            (raw / "2026-10-15.jsonl").write_text(json.dumps(records[1], ensure_ascii=False) + "\n", encoding="utf-8")
            cfg = MemGraphConfig(
                raw_memory_dir=str(raw),
                plugin_data_dir=str(root / "derived"),
                embedding=EmbeddingConfig(local_fallback=True),
            )
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                stats = plugin.get_stats()
                self.assertGreater(stats["indexed_vectors"], 0)
                # Cross-lingual English query with ZERO overlapping Chinese tokens MUST hit via vector_global!
                res_mem = plugin.query("OOM memory leak")
                self.assertIn("vector_global", res_mem.decision.arms_used)
                self.assertTrue(any("内存占用" in h.title for h in res_mem.hits))
                res_ld = plugin.query("STM32 linker script")
                self.assertTrue(any("链接脚本" in h.title for h in res_ld.hits))

    def test_directory_service_excludes_plugin_data_dir_nested_inside_watch_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            proj = ws / "my-proj"
            data_dir = proj / "data"
            src_dir = proj / "src"
            (data_dir / "daily_summaries").mkdir(parents=True)
            src_dir.mkdir(parents=True)
            (proj / "pyproject.toml").write_text("[project]\nname='my-proj'\n", encoding="utf-8")
            raw = root / "raw"
            raw.mkdir()

            cfg = MemGraphConfig(
                raw_memory_dir=str(raw),
                plugin_data_dir=str(data_dir),
                directory=DirectoryConfig(watch_roots=[str(ws)]),
            )
            with DshMemGraphPlugin(cfg) as plugin:
                plugin.sync()
                tracked_paths = [d.path.lower() for d in plugin.container.directory_store.list_directories(only_existing=True)]
                self.assertTrue(any(p.endswith("src") for p in tracked_paths))
                self.assertFalse(any(p.endswith("data") or "daily_summaries" in p for p in tracked_paths))

    def test_git_workspace_activity_ingests_commits_idempotently_and_links_to_project(self) -> None:
        import subprocess

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            proj = ws / "alpha-repo"
            proj.mkdir(parents=True)
            (proj / "README.md").write_text("# alpha-repo\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(proj), "init"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(proj), "config", "user.email", "test@example.com"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(proj), "config", "user.name", "Test User"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(proj), "add", "README.md"], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(proj), "commit", "-m", "feat: implement bi-temporal graph sync"],
                check=True,
                capture_output=True,
            )

            raw = root / "raw"
            raw.mkdir()
            cfg = MemGraphConfig(
                raw_memory_dir=str(raw),
                plugin_data_dir=str(root / "derived"),
                directory=DirectoryConfig(watch_roots=[str(ws)], ingest_git_commits=True),
            )
            with DshMemGraphPlugin(cfg) as plugin:
                r1 = plugin.sync()
                self.assertGreaterEqual(r1["summarization"].get("git_milestone_events", 0), 1)
                # Second sync must be idempotent (0 new duplicate git events)
                r2 = plugin.sync()
                self.assertEqual(r2["summarization"].get("git_milestone_events", 0), 0)

                res = plugin.query("bi-temporal graph sync")
                ev_hits = [h for h in res.hits if h.node_type == "event" and h.source_origin == "workspace_activity"]
                self.assertTrue(ev_hits)
                detail = plugin.fetch_event_detail(ev_hits[0].node_id)
                self.assertTrue(detail["found"])
                self.assertIn("Workspace Git Activity", detail["snippets"][0]["raw_content"])

    def test_zstd_http_bridge_fallback_when_python_lacks_zstd(self) -> None:
        import http.server
        import os
        import threading
        from unittest.mock import patch
        from dsh_memgraph.adapters.raw_memory import local_files

        expected = b'{"type":"session","id":"s1"}\n'

        class _BridgeHandler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                if self.headers.get("Authorization") != "Bearer tok-123":
                    self.send_response(401)
                    self.end_headers()
                    return
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                self.send_response(200)
                self.send_header("Content-Length", str(len(expected)))
                self.end_headers()
                self.wfile.write(expected)

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

        srv = http.server.HTTPServer(("127.0.0.1", 0), _BridgeHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            orig_import = __import__

            def _block_zstd(name, *args, **kwargs):
                if name in {"compression", "zstandard"} or name.startswith("compression."):
                    raise ImportError("simulated Python 3.12 without zstd")
                return orig_import(name, *args, **kwargs)

            with (
                patch("builtins.__import__", side_effect=_block_zstd),
                patch.dict(
                    os.environ,
                    {
                        "DSH_MEMGRAPH_ZSTD_URL": f"http://127.0.0.1:{port}/v1/zstd/decompress",
                        "DSH_MEMGRAPH_ZSTD_TOKEN": "tok-123",
                    },
                ),
            ):
                out = local_files._decompress_zstd(b"fake-zstd-frame")
                self.assertEqual(out, expected)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
