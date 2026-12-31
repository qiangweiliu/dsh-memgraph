"""L5A: Thread-safe ExecutionTraceHub implementing ExecutionObserverPort with SSE fan-out."""

from __future__ import annotations

import logging
import queue
import threading
import time
import uuid

_logger = logging.getLogger("dsh_memgraph.telemetry")
from collections import deque
from datetime import datetime, timezone
from typing import Any

from dsh_memgraph.domain.cancellation import CancellationToken
from dsh_memgraph.domain.events import (
    ExecutionRunSnapshot,
    ExecutionStageSnapshot,
    PipelineKind,
    StageState,
)
from dsh_memgraph.domain.ports import ExecutionObserverPort


POLICY_RECOVERY_NOTES: dict[str, str] = {
    "immediate_abort": "已立即中止只读查询，零写入副作用并立刻释放资源",
    "watermark_preserved": "已安全中止同步，水位线未推进，下次同步将自动幂等续传",
    "atomic_shield_boundary": "已在单天原子事务提交边界安全停止，图谱无撕裂，水位线未推进",
    "checkpoint_paused": "已在治理检查点安全暂停，已完成阶段成果已保留",
}


QUERY_STAGE_DEFS: list[tuple[str, str, str]] = [
    ("q_request", "L5", "dsh 查询入口"),
    ("q_grounding", "L4", "上下文锚定"),
    ("q_arbiter", "L4", "两级裁决器"),
    ("q_arm_ppr", "L4", "PPR 图谱召回"),
    ("q_arm_fts", "L4", "FTS5 BM25 召回"),
    ("q_arm_vec", "L4", "Vector 语义召回"),
    ("q_fusion", "L4", "RRF 融合重排"),
    ("q_escalate", "L4", "升级门控"),
    ("q_hydrate", "L4", "按需溯源水合"),
    ("q_output", "L5", "返回结果"),
]

SYNC_STAGE_DEFS: list[tuple[str, str, str]] = [
    ("s_trigger", "L5", "同步 / 监听触发"),
    ("s_dir_scan", "L1B", "目录扫描 & 项目识别"),
    ("s_sum_sync", "L1A", "水位线 & 按天总结"),
    ("s_event_bus", "L5", "EventBus Delta 投递"),
    ("s_graph_delta", "L2A", "增量构图 & 双时态失效"),
    ("s_search_index", "L3", "FTS5 / Vector 索引"),
    ("s_done", "L5", "同步完成"),
]

CONSOLIDATE_STAGE_DEFS: list[tuple[str, str, str]] = [
    ("c_trigger", "L5", "触发后台治理"),
    ("c_entity", "L2C", "实体别名消歧"),
    ("c_community", "L2C", "社区聚类摘要"),
    ("c_decay", "L2C", "边权重衰减归档"),
    ("c_sleep", "L2C", "Sleep-Time 技能提炼与演化"),
    ("c_done", "L5", "治理完成"),
]


def parse_or_create_traceparent(traceparent: str | None = None) -> tuple[str, str, str | None]:
    """Parse W3C `traceparent` (`00-<trace_id>-<parent_span_id>-<flags>`) or mint fresh OTel IDs."""
    raw = (traceparent or "").strip()
    if raw:
        parts = raw.split("-")
        if len(parts) >= 4 and len(parts[1]) == 32 and len(parts[2]) == 16:
            return parts[1].lower(), uuid.uuid4().hex[:16], parts[2].lower()
    return uuid.uuid4().hex, uuid.uuid4().hex[:16], None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class ExecutionTraceHub(ExecutionObserverPort):
    """Stores recent execution runs in a bounded ring buffer and fans out live SSE events."""

    def __init__(self, max_history: int = 40) -> None:
        self._lock = threading.RLock()
        self._runs: deque[ExecutionRunSnapshot] = deque(maxlen=max_history)
        self._runs_by_id: dict[str, ExecutionRunSnapshot] = {}
        self._run_perf_starts: dict[str, float] = {}
        self._stage_perf_starts: dict[tuple[str, str], float] = {}
        self._run_delays_ms: dict[str, int] = {}
        self._subscribers: list[tuple[queue.Queue[dict[str, Any]], str | None]] = []
        self._local = threading.local()
        self._active_run_ids: set[str] = set()
        self._run_tokens: dict[str, CancellationToken] = {}
        self._request_to_run: dict[str, str] = {}

    def register_cancellation(
        self,
        run_id: str,
        token: CancellationToken,
        *,
        request_id: str | None = None,
    ) -> None:
        if not run_id:
            return
        with self._lock:
            self._run_tokens[run_id] = token
            if request_id:
                self._request_to_run[str(request_id)] = run_id

    def cancel(
        self,
        *,
        run_id: str | None = None,
        request_id: str | None = None,
        session_id: str | None = None,
        reason: str = "cancelled",
    ) -> list[str]:
        """Signal cooperative cancellation for matching active runs and return cancelled run_ids."""
        targets: list[tuple[str, CancellationToken]] = []
        with self._lock:
            if run_id:
                tok = self._run_tokens.get(run_id)
                if tok is not None:
                    targets.append((run_id, tok))
            elif request_id:
                rid = self._request_to_run.get(str(request_id))
                if rid and rid in self._run_tokens:
                    targets.append((rid, self._run_tokens[rid]))
            elif session_id is not None:
                for rid in list(self._active_run_ids):
                    run = self._runs_by_id.get(rid)
                    tok = self._run_tokens.get(rid)
                    if run is not None and tok is not None and run.session_id == session_id:
                        targets.append((rid, tok))
            else:
                for rid in list(self._active_run_ids):
                    tok = self._run_tokens.get(rid)
                    if tok is not None:
                        targets.append((rid, tok))
        cancelled_ids: list[str] = []
        for rid, tok in targets:
            tok.cancel(reason)
            cancelled_ids.append(rid)
        return cancelled_ids

    def start_run(
        self,
        pipeline: PipelineKind,
        title: str,
        stage_defs: list[tuple[str, str, str]],
        step_delay_ms: int = 0,
        session_id: str | None = None,
        traceparent: str | None = None,
        otel_attributes: dict[str, Any] | None = None,
    ) -> str:
        run_id = f"run:{pipeline.value}:{uuid.uuid4().hex[:8]}"
        now_iso = _utc_now_iso()
        trace_id, span_id, parent_span_id = parse_or_create_traceparent(traceparent)
        attrs: dict[str, Any] = {
            "gen_ai.system": "dsh-memgraph",
            "dsh.pipeline": pipeline.value,
        }
        if session_id:
            attrs["mcp.session.id"] = session_id
        if otel_attributes:
            attrs.update(otel_attributes)
        stages = {
            sid: ExecutionStageSnapshot(stage_id=sid, layer=layer, label=label, state=StageState.IDLE)
            for sid, layer, label in stage_defs
        }
        snapshot = ExecutionRunSnapshot(
            run_id=run_id,
            pipeline=pipeline,
            title=title,
            session_id=session_id,
            trace_id=trace_id,
            span_id=span_id,
            parent_span_id=parent_span_id,
            otel_attributes=attrs,
            status="running",
            current_stage_id=None,
            started_at=now_iso,
            stages=stages,
            stage_order=[sid for sid, _, _ in stage_defs],
        )
        with self._lock:
            if len(self._runs) == self._runs.maxlen:
                evicted = self._runs[0]
                self._runs_by_id.pop(evicted.run_id, None)
                self._run_perf_starts.pop(evicted.run_id, None)
                self._run_delays_ms.pop(evicted.run_id, None)
            self._runs.append(snapshot)
            self._runs_by_id[run_id] = snapshot
            self._run_perf_starts[run_id] = time.perf_counter()
            self._run_delays_ms[run_id] = max(0, int(step_delay_ms))
            self._active_run_ids.add(run_id)
            self._set_thread_run(pipeline, run_id)
            payload = {"event": "run_started", "session_id": session_id, "run": snapshot.to_dict()}
        self._broadcast(payload, session_id=session_id)
        return run_id

    def active_run_id(self, pipeline: PipelineKind | None = None) -> str | None:
        stack: dict[str, str] = getattr(self._local, "active_runs", {})
        if pipeline is not None:
            return stack.get(pipeline.value)
        return getattr(self._local, "last_run_id", None)

    def update_stage(
        self,
        run_id: str | None,
        stage_id: str,
        state: StageState,
        summary: str = "",
        metrics: dict[str, Any] | None = None,
    ) -> None:
        if not run_id:
            return
        now_iso = _utc_now_iso()
        now_perf = time.perf_counter()
        delay_ms = 0
        payload: dict[str, Any] | None = None

        with self._lock:
            run = self._runs_by_id.get(run_id)
            if run is None or stage_id not in run.stages:
                return
            stage = run.stages[stage_id]
            stage.state = state
            if summary:
                stage.summary = summary
            if metrics:
                stage.metrics.update(metrics)

            key = (run_id, stage_id)
            if state == StageState.RUNNING:
                stage.started_at = now_iso
                self._stage_perf_starts[key] = now_perf
                run.current_stage_id = stage_id
            elif state in {
                StageState.DONE,
                StageState.ESCALATED,
                StageState.SKIPPED,
                StageState.CANCELLED,
                StageState.ERROR,
            }:
                stage.ended_at = now_iso
                start_perf = self._stage_perf_starts.pop(key, None)
                if start_perf is not None:
                    stage.duration_ms = round((now_perf - start_perf) * 1000.0, 2)
                elif stage.duration_ms is None:
                    stage.duration_ms = 0.0
                if state in {StageState.ESCALATED, StageState.CANCELLED, StageState.ERROR}:
                    run.current_stage_id = stage_id

            run.timeline.append(
                {
                    "ts": now_iso,
                    "stage_id": stage_id,
                    "layer": stage.layer,
                    "label": stage.label,
                    "state": state.value,
                    "duration_ms": stage.duration_ms,
                    "summary": stage.summary,
                }
            )
            delay_ms = self._run_delays_ms.get(run_id, 0)
            run_session_id = run.session_id
            run_token = self._run_tokens.get(run_id)
            payload = {
                "event": "stage_updated",
                "run_id": run_id,
                "session_id": run_session_id,
                "pipeline": run.pipeline.value,
                "current_stage_id": run.current_stage_id,
                "stage": stage.to_dict(),
                "timeline_entry": run.timeline[-1],
            }

        if payload is not None:
            self._broadcast(payload, session_id=run_session_id)
        # Apply optional demo pacing delay ONLY after a stage completes — wake immediately if cancelled
        if delay_ms > 0 and state in {StageState.DONE, StageState.ESCALATED, StageState.SKIPPED}:
            if run_token is not None:
                run_token.wait_or_cancel(delay_ms / 1000.0)
            else:
                time.sleep(delay_ms / 1000.0)

    def mark_cancelled(
        self,
        run_id: str,
        stage_id: str,
        *,
        policy: str,
        reason: str,
        partial_result: dict[str, Any] | None = None,
    ) -> None:
        """Record stage-accurate cancellation state, skip remaining idle stages, and finalize run."""
        if not run_id:
            return
        note = POLICY_RECOVERY_NOTES.get(policy, "流程已安全中断")
        target_stage = stage_id
        remaining_idle: list[str] = []
        with self._lock:
            run = self._runs_by_id.get(run_id)
            if run is None:
                return
            if not target_stage or target_stage not in run.stages:
                target_stage = run.current_stage_id or (run.stage_order[-1] if run.stage_order else "")
            for sid in run.stage_order:
                st = run.stages[sid]
                if sid != target_stage and st.state == StageState.IDLE:
                    remaining_idle.append(sid)

        if target_stage:
            self.update_stage(
                run_id,
                target_stage,
                StageState.CANCELLED,
                summary=f"{note}（原因: {reason}）",
                metrics={"policy": policy, "reason": reason, "partial_result": partial_result or {}},
            )
        for sid in remaining_idle:
            self.update_stage(run_id, sid, StageState.SKIPPED, summary="因前置阶段中断已跳过")

        self.finish_run(
            run_id,
            status="cancelled",
            result_summary={
                "cancelled": True,
                "stage": target_stage,
                "policy": policy,
                "reason": reason,
                "recovery_note": note,
                "partial_result": partial_result or {},
            },
        )

    def finish_run(
        self,
        run_id: str,
        status: str = "done",
        result_summary: dict[str, Any] | None = None,
    ) -> None:
        if not run_id:
            return
        now_iso = _utc_now_iso()
        now_perf = time.perf_counter()
        payload: dict[str, Any] | None = None
        run_session_id: str | None = None

        with self._lock:
            run = self._runs_by_id.get(run_id)
            if run is None:
                return
            run.status = status
            run.ended_at = now_iso
            start_perf = self._run_perf_starts.pop(run_id, None)
            if start_perf is not None:
                run.duration_ms = round((now_perf - start_perf) * 1000.0, 2)
            if result_summary:
                run.result_summary.update(result_summary)
            self._active_run_ids.discard(run_id)
            self._run_tokens.pop(run_id, None)
            stale_reqs = [req for req, rid in self._request_to_run.items() if rid == run_id]
            for req in stale_reqs:
                self._request_to_run.pop(req, None)
            self._clear_thread_run(run.pipeline, run_id)
            run_session_id = run.session_id
            payload = {"event": "run_finished", "session_id": run_session_id, "run": run.to_dict()}

        if payload is not None:
            self._broadcast(payload, session_id=run_session_id)

    def list_runs(self, limit: int = 30, session_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                r
                for r in self._runs
                if session_id is None or r.session_id == session_id
            ][-limit:]
            return [r.to_dict() for r in reversed(items)]

    def list_sessions(self) -> list[str]:
        with self._lock:
            seen: list[str] = []
            for r in reversed(self._runs):
                if r.session_id and r.session_id not in seen:
                    seen.append(r.session_id)
            return seen

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            run = self._runs_by_id.get(run_id)
            return run.to_dict() if run else None

    def get_status(self, session_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            scoped = [r for r in self._runs if session_id is None or r.session_id == session_id]
            latest = scoped[-1] if scoped else None
            active = None
            for r in reversed(scoped):
                if r.run_id in self._active_run_ids:
                    active = r
                    break
            target = active or latest
            stage_label = None
            if target and target.current_stage_id and target.current_stage_id in target.stages:
                stage_label = target.stages[target.current_stage_id].label
            return {
                "busy": active is not None,
                "session_id": session_id,
                "active_run_id": active.run_id if active else None,
                "latest_run_id": latest.run_id if latest else None,
                "pipeline": target.pipeline.value if target else None,
                "current_stage_id": target.current_stage_id if target else None,
                "current_stage_label": stage_label,
                "status": target.status if target else "idle",
                "total_runs": len(scoped),
                "sessions": self.list_sessions(),
            }

    def subscribe(self, session_id: str | None = None) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)
        with self._lock:
            self._subscribers.append((q, session_id))
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers = [(sq, sid) for sq, sid in self._subscribers if sq is not q]

    def _broadcast(self, payload: dict[str, Any], session_id: str | None = None) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for q, sub_session in subscribers:
            # If subscriber pinned a specific session_id, only deliver matching session events
            if sub_session is not None and session_id != sub_session:
                continue
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except queue.Empty:
                    pass

    def broadcast_custom(self, payload: dict[str, Any], session_id: str | None = None) -> None:
        self._broadcast(payload, session_id=session_id)

    def _set_thread_run(self, pipeline: PipelineKind, run_id: str) -> None:
        stack: dict[str, str] = getattr(self._local, "active_runs", None) or {}
        stack[pipeline.value] = run_id
        self._local.active_runs = stack
        self._local.last_run_id = run_id

    def _clear_thread_run(self, pipeline: PipelineKind, run_id: str) -> None:
        stack: dict[str, str] = getattr(self._local, "active_runs", None) or {}
        if stack.get(pipeline.value) == run_id:
            stack.pop(pipeline.value, None)
        if getattr(self._local, "last_run_id", None) == run_id:
            self._local.last_run_id = None


TOKEN_LAYER_LABELS: dict[str, str] = {
    "L1A_summarization": "L1A 总结层",
    "L2C_community": "L2C 社区治理层",
    "L4_arbiter": "L4 检索策略裁决",
    "L4_push_gate_s1": "L4 注入裁决 (阶段1)",
    "L4_push_gate_s2": "L4 渐进钻取 (阶段2)",
    "L4_prompt_injection": "主对话记忆注入增量 (估算)",
    "other": "其他模型调用",
}


class TokenUsageStore:
    """Thread-safe, atomic JSON-backed per-layer token usage tracker."""

    def __init__(
        self,
        file_path: "Path | None" = None,
        trace_hub: ExecutionTraceHub | None = None,
    ) -> None:
        from pathlib import Path
        import json
        import os

        self._Path = Path
        self._json = json
        self._os = os
        self._lock = threading.RLock()
        self._path = Path(file_path) if file_path is not None else None
        self._trace_hub = trace_hub
        self._by_layer: dict[str, dict[str, Any]] = {}
        self._recent: list[dict[str, Any]] = []
        self._updated_at: str | None = None
        self._load()

    def _empty_layer(self, layer: str) -> dict[str, Any]:
        return {
            "layer": layer,
            "label": TOKEN_LAYER_LABELS.get(layer, layer),
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "total_tokens": 0,
            "last_model": None,
            "last_at": None,
        }

    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            raw = self._json.loads(self._path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                if isinstance(raw.get("by_layer"), dict):
                    self._by_layer = raw["by_layer"]
                if isinstance(raw.get("recent"), list):
                    self._recent = raw["recent"][:30]
                self._updated_at = raw.get("updated_at")
        except Exception as exc:
            _logger.warning("Failed to load token_usage.json (%s): %s", self._path, exc)

    def _save_locked(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(
                self._json.dumps(self._snapshot_locked(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self._os.replace(tmp, self._path)
        except Exception as exc:
            _logger.warning("Failed to save token_usage.json (%s): %s", self._path, exc)

    def _snapshot_locked(self) -> dict[str, Any]:
        totals = {
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "total_tokens": 0,
        }
        ordered_layers: dict[str, dict[str, Any]] = {}
        keys = list(TOKEN_LAYER_LABELS.keys()) + [k for k in self._by_layer if k not in TOKEN_LAYER_LABELS]
        for k in keys:
            row = self._by_layer.get(k)
            if row is None:
                continue
            row.setdefault("label", TOKEN_LAYER_LABELS.get(k, k))
            ordered_layers[k] = dict(row)
            # Exclude estimated prompt injection from real LLM billing totals
            if k != "L4_prompt_injection":
                totals["calls"] += int(row.get("calls", 0))
                totals["input_tokens"] += int(row.get("input_tokens", 0))
                totals["output_tokens"] += int(row.get("output_tokens", 0))
                totals["cache_read_tokens"] += int(row.get("cache_read_tokens", 0))
                totals["cache_write_tokens"] += int(row.get("cache_write_tokens", 0))
                totals["total_tokens"] += int(row.get("total_tokens", 0))
        return {
            "updated_at": self._updated_at,
            "totals": totals,
            "by_layer": ordered_layers,
            "recent": list(self._recent[:20]),
        }

    def record(
        self,
        *,
        layer: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
        total_tokens: int = 0,
        model: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        layer_key = (layer or "other").strip() or "other"
        in_t = max(0, int(input_tokens or 0))
        out_t = max(0, int(output_tokens or 0))
        cr_t = max(0, int(cache_read_tokens or 0))
        cw_t = max(0, int(cache_write_tokens or 0))
        tot_t = max(0, int(total_tokens or 0)) or (in_t + out_t + cr_t + cw_t)
        now = _utc_now_iso()

        with self._lock:
            row = self._by_layer.get(layer_key) or self._empty_layer(layer_key)
            row["calls"] = int(row.get("calls", 0)) + 1
            row["input_tokens"] = int(row.get("input_tokens", 0)) + in_t
            row["output_tokens"] = int(row.get("output_tokens", 0)) + out_t
            row["cache_read_tokens"] = int(row.get("cache_read_tokens", 0)) + cr_t
            row["cache_write_tokens"] = int(row.get("cache_write_tokens", 0)) + cw_t
            row["total_tokens"] = int(row.get("total_tokens", 0)) + tot_t
            if model:
                row["last_model"] = str(model)
            row["last_at"] = now
            self._by_layer[layer_key] = row
            self._updated_at = now
            self._recent.insert(
                0,
                {
                    "ts": now,
                    "layer": layer_key,
                    "label": row["label"],
                    "model": model,
                    "input_tokens": in_t,
                    "output_tokens": out_t,
                    "cache_read_tokens": cr_t,
                    "cache_write_tokens": cw_t,
                    "total_tokens": tot_t,
                    "session_id": session_id,
                },
            )
            self._recent = self._recent[:30]
            self._save_locked()
            snap = self._snapshot_locked()

        if self._trace_hub is not None:
            self._trace_hub.broadcast_custom(
                {"event": "token_usage_updated", "usage": snap},
                session_id=None,
            )
        return snap

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_locked()

    def reset(self) -> dict[str, Any]:
        with self._lock:
            self._by_layer = {}
            self._recent = []
            self._updated_at = _utc_now_iso()
            self._save_locked()
            snap = self._snapshot_locked()
        if self._trace_hub is not None:
            self._trace_hub.broadcast_custom(
                {"event": "token_usage_updated", "usage": snap},
                session_id=None,
            )
        return snap
