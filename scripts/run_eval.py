"""End-to-end Chinese work-scenario evaluation benchmark for dsh-memgraph v0.3.0.

Measures real retrieval accuracy, strict temporal abstention, bi-temporal state evolution,
standing preference/constraint retention, CJK identifier/synonym recall, directory/Repo-Map
anchoring, prompt-cache determinism, and p50/p95 query latency — zero external API required.
"""

from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable

from dsh_memgraph.app.plugin import DshMemGraphPlugin
from dsh_memgraph.domain.config import DirectoryConfig, MemGraphConfig
from dsh_memgraph.domain.models import (
    DaySummary,
    FactClaim,
    MemoryEvent,
    ProvenancePointer,
)
from dsh_memgraph.domain.ports import DayExtractorPort, RawMemoryRecord


@dataclass
class EvalCase:
    case_id: str
    category: str
    query: str
    check: Callable[[DshMemGraphPlugin, dict[str, Any]], tuple[bool, str]]
    cwd: str | None = None
    include_invalidated: bool = False
    top_k: int = 6


class _FixtureExtractor(DayExtractorPort):
    """Deterministic high-fidelity fixture extractor simulating LLM-extracted multi-day memories."""

    def extract_day(self, day: str, records: list[RawMemoryRecord]) -> DaySummary:
        src = records[0].source_path if records else f"{day}.jsonl"
        prov = [
            ProvenancePointer(
                source_path=src,
                start_line=1,
                end_line=max(1, len(records)),
                record_ids=[r.record_id for r in records[:4]],
                session_id=f"sess-{day}",
                time_start=f"{day}T10:00:00",
                time_end=f"{day}T11:00:00",
                excerpt=records[0].content[:120] if records else "",
            )
        ]
        events: list[MemoryEvent] = []
        if day == "2026-11-10":
            events.append(
                MemoryEvent(
                    event_id="evt:2026-11-10:cache01",
                    day=day,
                    title="alpha-api 缓存选型采用 Redis",
                    summary="用户确认 alpha-api 初期采用 Redis 作为会话缓存；记录已知坑点：不要在高频热路径使用 KEYS *",
                    occurred_at="2026-11-10T10:30:00",
                    importance=0.90,
                    event_kind="decision",
                    source_turns=6,
                    decisions=["alpha-api 初期选用 Redis 缓存"],
                    pitfalls=["不要在高频热路径使用 KEYS *，会导致阻塞"],
                    fact_claims=[FactClaim("alpha-api", "uses_cache", "Redis", "2026-11-10T10:30:00")],
                    entities=["alpha-api", "Redis"],
                    related_paths=["{{ALPHA_DIR}}"],
                    provenance=prov,
                )
            )
            events.append(
                MemoryEvent(
                    event_id="evt:2026-11-10:pref01",
                    day=day,
                    title="长期偏好：代码修改后必须运行全量单测",
                    summary="用户明确长期偏好：每次修改核心逻辑后必须运行全量单元测试与架构边界守卫测试",
                    occurred_at="2026-11-10T11:00:00",
                    importance=0.92,
                    event_kind="preference",
                    source_turns=2,
                    decisions=["每次修改后必须运行 unittest 与架构守卫"],
                    entities=["unittest", "architecture"],
                    provenance=prov,
                )
            )
        elif day == "2026-11-27":
            events.append(
                MemoryEvent(
                    event_id="evt:2026-11-27:video01",
                    day=day,
                    title="EVE 视频流水线完成 ww2-economy 配音成片",
                    summary="使用 Edge 神经男声 zh-CN-YunxiNeural 完成了 06-ww2-economy 1080p 成片渲染与质检",
                    occurred_at="2026-11-27T22:15:00",
                    importance=0.94,
                    event_kind="task",
                    source_turns=8,
                    decisions=["配音采用 zh-CN-YunxiNeural"],
                    entities=["EVE", "ww2-economy", "zh-CN-YunxiNeural"],
                    related_paths=["{{EVE_DIR}}"],
                    provenance=prov,
                )
            )
        elif day == "2026-12-15":
            events.append(
                MemoryEvent(
                    event_id="evt:2026-12-15:valkey01",
                    day=day,
                    title="alpha-api 缓存迁移至 Valkey 并修复保存缺陷",
                    summary="用户决定将 alpha-api 缓存从 Redis 迁移至 Valkey，并修复了 extraPrompts 手动修改无法保存的缺陷",
                    occurred_at="2026-12-15T16:00:00",
                    importance=0.95,
                    event_kind="decision",
                    source_turns=10,
                    decisions=[
                        "alpha-api 缓存迁移至 Valkey",
                        "[状态演进:resolve] extraPrompts 手动修改无法保存缺陷已修复",
                    ],
                    fact_claims=[FactClaim("alpha-api", "uses_cache", "Valkey", "2026-12-15T16:00:00")],
                    entities=["alpha-api", "Valkey", "extraPrompts"],
                    related_paths=["{{ALPHA_DIR}}"],
                    provenance=prov,
                )
            )
            events.append(
                MemoryEvent(
                    event_id="evt:2026-12-15:cons01",
                    day=day,
                    title="负向约束：禁止在 Windows PowerShell 5.1 使用 && 链式命令",
                    summary="排查报错结论：PowerShell 5.1 不支持 &&，必须用分号 ; 并检查 $LASTEXITCODE",
                    occurred_at="2026-12-15T17:00:00",
                    importance=0.88,
                    event_kind="constraint",
                    source_turns=3,
                    pitfalls=["Windows PowerShell 5.1 中禁止使用 &&"],
                    entities=["PowerShell"],
                    provenance=prov,
                )
            )
        elif day == "2026-12-28":
            events.append(
                MemoryEvent(
                    event_id="evt:2026-12-28:mem01",
                    day=day,
                    title="dsh-memgraph 完成分层 Token 统计与自包含目录升级",
                    summary="完成 /token-usage 分层统计、/settings/data-dir 自定义存储目录与 Prompt Cache 保护",
                    occurred_at="2026-12-28T21:30:00",
                    importance=0.93,
                    event_kind="task",
                    source_turns=12,
                    decisions=["默认数据全部保存在插件 data/ 目录内"],
                    entities=["dsh-memgraph", "token-usage", "Prompt Cache"],
                    related_paths=["{{MEM_DIR}}"],
                    provenance=prov,
                )
            )
        return DaySummary(
            day=day,
            overview=f"{day} 共梳理 {len(events)} 件工作记录：" + "；".join(e.title for e in events),
            events=events,
            source_files=[src],
            record_count=len(records),
        )


def run_benchmark() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        raw_dir = root / "raw"
        data_dir = root / "data"
        ws_root = root / "workspaces"
        alpha_dir = ws_root / "alpha-api"
        eve_dir = ws_root / "eve-video"
        mem_dir = ws_root / "dsh-memgraph"
        for d in (raw_dir, alpha_dir / "src", eve_dir / "docs", mem_dir / "src"):
            d.mkdir(parents=True, exist_ok=True)

        (alpha_dir / "pyproject.toml").write_text(
            '[project]\nname = "alpha-api"\ndescription = "Core gateway API service with Valkey session cache"\n',
            encoding="utf-8",
        )
        (eve_dir / "package.json").write_text(
            json.dumps({"name": "eve-video", "description": "MG animation video production pipeline with Edge TTS"}),
            encoding="utf-8",
        )
        (mem_dir / "pyproject.toml").write_text(
            '[project]\nname = "dsh-memgraph"\ndescription = "Bi-temporal knowledge-graph global memory plugin for dsh"\n',
            encoding="utf-8",
        )

        for day, text in (
            ("2026-11-10", "alpha-api uses Redis cache; user preference run full tests"),
            ("2026-11-27", "EVE ww2-economy rendered with zh-CN-YunxiNeural"),
            ("2026-12-15", "alpha-api migrated cache to Valkey; fixed extraPrompts bug; PowerShell constraint"),
            ("2026-12-28", "dsh-memgraph token-usage and self-contained data dir"),
        ):
            (raw_dir / f"{day}.md").write_text(f"# {day}\n{text}\n", encoding="utf-8")

        extractor = _FixtureExtractor()
        orig_extract = extractor.extract_day

        def _patched_extract(day: str, records: list[RawMemoryRecord]) -> DaySummary:
            ds = orig_extract(day, records)
            for ev in ds.events:
                ev.related_paths = [
                    p.replace("{{ALPHA_DIR}}", str(alpha_dir))
                    .replace("{{EVE_DIR}}", str(eve_dir))
                    .replace("{{MEM_DIR}}", str(mem_dir))
                    for p in ev.related_paths
                ]
            return ds

        extractor.extract_day = _patched_extract  # type: ignore[method-assign]

        cfg = MemGraphConfig(
            raw_memory_dir=str(raw_dir),
            plugin_data_dir=str(data_dir),
            directory=DirectoryConfig(watch_roots=[str(ws_root)]),
        )

        latencies_ms: list[float] = []
        results: list[dict[str, Any]] = []

        with DshMemGraphPlugin(cfg, extractor=extractor) as plugin:
            plugin.sync(force=True)
            plugin.consolidate()

            cases: list[EvalCase] = [
                EvalCase(
                    "E01_bitemporal_latest_state",
                    "state_evolution",
                    "alpha-api 现在用的什么缓存？",
                    lambda _p, r: (
                        any("Valkey" in (h["title"] + h["summary"]) for h in r["hits"][:3]),
                        f"top={[h['node_id'] for h in r['hits'][:3]]}",
                    ),
                ),
                EvalCase(
                    "E02_bitemporal_history_time_travel",
                    "state_evolution",
                    "alpha-api 之前用的是什么缓存？",
                    lambda _p, r: (
                        r["decision"]["include_invalidated"] is True
                        and any("Redis" in (h["title"] + h["summary"]) for h in r["hits"]),
                        f"incl_inv={r['decision']['include_invalidated']}, hits={[h['node_id'] for h in r['hits'][:4]]}",
                    ),
                    include_invalidated=True,
                ),
                EvalCase(
                    "E03_strict_date_hit",
                    "temporal_accuracy",
                    "2026-11-27 做了什么工作？",
                    lambda _p, r: (
                        len(r["hits"]) >= 1 and all(h["day"] == "2026-11-27" for h in r["hits"]),
                        f"days={[h['day'] for h in r['hits']]}",
                    ),
                ),
                EvalCase(
                    "E04_strict_date_empty_abstention",
                    "temporal_abstention",
                    "2026-12-20 做了什么任务？",
                    lambda _p, r: (
                        r["decision"]["detected_days"] == ["2026-12-20"] and len(r["hits"]) == 0,
                        f"detected={r['decision']['detected_days']}, hits={len(r['hits'])}",
                    ),
                ),
                EvalCase(
                    "E05_date_regex_false_positive_guard",
                    "temporal_guard",
                    "请检查第1-3步和3-5行里 Valkey 的配置",
                    lambda _p, r: (
                        r["decision"]["detected_days"] == [] and any("Valkey" in h["title"] for h in r["hits"]),
                        f"detected={r['decision']['detected_days']}, hits={len(r['hits'])}",
                    ),
                ),
                EvalCase(
                    "E06_local_cwd_anchoring",
                    "local_grounding",
                    "当前项目的缓存和 extraPrompts 修复情况",
                    lambda _p, r: (
                        r["decision"]["anchor_project_id"] is not None
                        and any("extraPrompts" in (h["title"] + h["summary"]) for h in r["hits"][:3]),
                        f"strategy={r['decision']['strategy']}, anchor={r['decision']['anchor_project_id']}",
                    ),
                    cwd=str(alpha_dir / "src"),
                ),
                EvalCase(
                    "E07_cross_project_video_recall",
                    "global_recall",
                    "EVE 视频流水线用的什么神经配音？",
                    lambda _p, r: (
                        any("zh-CN-YunxiNeural" in (h["title"] + h["summary"]) for h in r["hits"][:2]),
                        f"top={[h['title'] for h in r['hits'][:2]]}",
                    ),
                ),
                EvalCase(
                    "E08_cjk_filler_identifier_recall",
                    "cjk_search",
                    "帮我查看一下当前 dsh-memgraph 怎么做的 token-usage 统计",
                    lambda _p, r: (
                        any("dsh-memgraph" in h["title"] for h in r["hits"][:2]),
                        f"top={[h['title'] for h in r['hits'][:2]]}",
                    ),
                ),
                EvalCase(
                    "E09_unrelated_query_zero_pollution",
                    "abstention",
                    "量子力学薛定谔方程的拉格朗日推导",
                    lambda _p, r: (
                        len(r["hits"]) == 0 or r["decision"].get("crag_verdict") in {"incorrect", "ambiguous"},
                        f"hits={len(r['hits'])}, crag={r['decision'].get('crag_verdict')}",
                    ),
                ),
                EvalCase(
                    "E10_standing_preferences_decay_free",
                    "preferences",
                    "查询常驻偏好与避坑约束",
                    lambda p, _r: (
                        len(p.list_preferences()) == 2
                        and {x["event_kind"] for x in p.list_preferences()} == {"preference", "constraint"},
                        f"prefs={[x['event_kind'] for x in p.list_preferences()]}",
                    ),
                ),
                EvalCase(
                    "E11_project_portfolio_summaries",
                    "project_map",
                    "列出本机项目画像",
                    lambda p, _r: (
                        len(p.list_projects()) == 3 and all(bool(pr["summary"]) for pr in p.list_projects()),
                        f"projects={[(pr['name'], bool(pr['summary'])) for pr in p.list_projects()]}",
                    ),
                ),
                EvalCase(
                    "E12_provenance_hydration",
                    "provenance",
                    "回溯 2026-12-15 事件原文",
                    lambda p, _r: (
                        p.fetch_event_detail("evt:2026-12-15:valkey01").get("found") is True
                        and len(p.fetch_event_detail("evt:2026-12-15:valkey01").get("snippets", [])) >= 1,
                        "detail hydrated",
                    ),
                ),
                EvalCase(
                    "E13_prompt_cache_determinism",
                    "determinism",
                    "alpha-api 缓存方案",
                    lambda p, r: (
                        [h["node_id"] for h in r["hits"]]
                        == [h.node_id for h in p.query("alpha-api 缓存方案", top_k=6).hits],
                        f"order={[h['node_id'] for h in r['hits'][:3]]}",
                    ),
                ),
            ]

            for case in cases:
                t0 = time.perf_counter()
                qres = plugin.query(
                    case.query,
                    cwd=case.cwd,
                    include_invalidated=case.include_invalidated,
                    top_k=case.top_k,
                ).to_dict()
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                latencies_ms.append(elapsed_ms)
                ok, detail = case.check(plugin, qres)
                results.append(
                    {
                        "case_id": case.case_id,
                        "category": case.category,
                        "passed": ok,
                        "latency_ms": elapsed_ms,
                        "detail": detail,
                    }
                )

        passed_count = sum(1 for r in results if r["passed"])
        total = len(results)
        sorted_lat = sorted(latencies_ms)
        p50 = round(statistics.median(sorted_lat), 2) if sorted_lat else 0.0
        p95 = round(sorted_lat[min(len(sorted_lat) - 1, int(len(sorted_lat) * 0.95))], 2) if sorted_lat else 0.0
        return {
            "passed": passed_count,
            "total": total,
            "pass_rate": round(passed_count / total, 4) if total else 0.0,
            "latency_p50_ms": p50,
            "latency_p95_ms": p95,
            "cases": results,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run dsh-memgraph end-to-end Chinese work-scenario eval benchmark.")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()
    report = run_benchmark()
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"dsh-memgraph Eval Scorecard: {report['passed']}/{report['total']} passed "
            f"({report['pass_rate'] * 100:.1f}%) | p50={report['latency_p50_ms']}ms, p95={report['latency_p95_ms']}ms"
        )
        for c in report["cases"]:
            mark = "PASS" if c["passed"] else "FAIL"
            print(f"  [{mark}] {c['case_id']} ({c['category']}, {c['latency_ms']}ms): {c['detail']}")
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
