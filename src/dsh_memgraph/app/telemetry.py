"""L5A: Thread-safe ExecutionTraceHub implementing ExecutionObserverPort with SSE fan-out."""

from __future__ import annotations

import queue
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any

from dsh_memgraph.domain.events import (
    ExecutionRunSnapshot,
    ExecutionStageSnapshot,
    PipelineKind,
    StageState,
)
from dsh_memgraph.domain.ports import ExecutionObserverPort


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
    ("c_done", "L5", "治理完成"),
]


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
        self._subscribers: list[queue.Queue[dict[str, Any]]] = []
        self._local = threading.local()
        self._active_run_ids: set[str] = set()

    def start_run(
        self,
        pipeline: PipelineKind,
        title: str,
        stage_defs: list[tuple[str, str, str]],
        step_delay_ms: int = 0,
    ) -> str:
        run_id = f"run:{pipeline.value}:{uuid.uuid4().hex[:8]}"
        now_iso = _utc_now_iso()
        stages = {
            sid: ExecutionStageSnapshot(stage_id=sid, layer=layer, label=label, state=StageState.IDLE)
            for sid, layer, label in stage_defs
        }
        snapshot = ExecutionRunSnapshot(
            run_id=run_id,
            pipeline=pipeline,
            title=title,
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
            payload = {"event": "run_started", "run": snapshot.to_dict()}
        self._broadcast(payload)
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
            elif state in {StageState.DONE, StageState.ESCALATED, StageState.SKIPPED, StageState.ERROR}:
                stage.ended_at = now_iso
                start_perf = self._stage_perf_starts.pop(key, None)
                if start_perf is not None:
                    stage.duration_ms = round((now_perf - start_perf) * 1000.0, 2)
                elif stage.duration_ms is None:
                    stage.duration_ms = 0.0
                if state in {StageState.ESCALATED, StageState.ERROR}:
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
            payload = {
                "event": "stage_updated",
                "run_id": run_id,
                "pipeline": run.pipeline.value,
                "current_stage_id": run.current_stage_id,
                "stage": stage.to_dict(),
                "timeline_entry": run.timeline[-1],
            }

        if payload is not None:
            self._broadcast(payload)
        if delay_ms > 0 and state in {StageState.RUNNING, StageState.DONE, StageState.ESCALATED}:
            time.sleep(delay_ms / 1000.0)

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
            self._clear_thread_run(run.pipeline, run_id)
            payload = {"event": "run_finished", "run": run.to_dict()}

        if payload is not None:
            self._broadcast(payload)

    def list_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._runs)[-limit:]
            return [r.to_dict() for r in reversed(items)]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            run = self._runs_by_id.get(run_id)
            return run.to_dict() if run else None

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            latest = self._runs[-1] if self._runs else None
            active = None
            for r in reversed(self._runs):
                if r.run_id in self._active_run_ids:
                    active = r
                    break
            target = active or latest
            stage_label = None
            if target and target.current_stage_id and target.current_stage_id in target.stages:
                stage_label = target.stages[target.current_stage_id].label
            return {
                "busy": active is not None,
                "active_run_id": active.run_id if active else None,
                "latest_run_id": latest.run_id if latest else None,
                "pipeline": target.pipeline.value if target else None,
                "current_stage_id": target.current_stage_id if target else None,
                "current_stage_label": stage_label,
                "status": target.status if target else "idle",
                "total_runs": len(self._runs),
            }

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _broadcast(self, payload: dict[str, Any]) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for q in subscribers:
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except queue.Empty:
                    pass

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
