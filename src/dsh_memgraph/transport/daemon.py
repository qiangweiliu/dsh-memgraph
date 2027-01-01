"""L5B: Lightweight local HTTP Daemon with real-time SSE telemetry & embedded Flow UI (/ui)."""

from __future__ import annotations

import json
import os
import queue
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from dsh_memgraph.app.plugin import DshMemGraphPlugin
from dsh_memgraph.domain.cancellation import CancellationToken
from dsh_memgraph.domain.exceptions import IsolationError, OperationCancelledError
from dsh_memgraph.transport.flow_ui import render_flow_ui_html


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        import sys

        exc_type = sys.exc_info()[0]
        if exc_type and issubclass(exc_type, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError)):
            return
        super().handle_error(request, client_address)


class LocalHTTPDaemon:
    """Thin localhost HTTP server exposing JSON APIs, real-time SSE /events, and interactive /ui."""

    def __init__(
        self,
        plugin: DshMemGraphPlugin,
        host: str | None = None,
        port: int | None = None,
        idle_sleep_seconds: float | None = None,
    ) -> None:
        self.plugin = plugin
        self.host = host or plugin.config.daemon.host
        self.port = port if port is not None else plugin.config.daemon.port
        env_idle = os.environ.get("DSH_MEMGRAPH_IDLE_SLEEP_SECONDS")
        if idle_sleep_seconds is not None:
            self.idle_sleep_seconds = max(0.0, float(idle_sleep_seconds))
        elif env_idle:
            try:
                self.idle_sleep_seconds = max(0.0, float(env_idle))
            except ValueError:
                self.idle_sleep_seconds = 0.0
        else:
            self.idle_sleep_seconds = 0.0
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._sleep_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._activity_lock = threading.Lock()
        self._last_activity_mono = time.monotonic()
        self._needs_sleep_pass = False

    def _touch_activity(self, *, mark_dirty: bool = False) -> None:
        with self._activity_lock:
            self._last_activity_mono = time.monotonic()
            if mark_dirty:
                self._needs_sleep_pass = True

    def _sleep_worker(self) -> None:
        poll = max(0.2, min(5.0, self.idle_sleep_seconds / 3.0))
        while not self._stop_event.wait(poll):
            with self._activity_lock:
                should_run = (
                    self._needs_sleep_pass
                    and (time.monotonic() - self._last_activity_mono) >= self.idle_sleep_seconds
                )
            if not should_run:
                continue
            status = self.plugin.get_execution_status()
            if status.get("busy"):
                continue
            with self._activity_lock:
                self._needs_sleep_pass = False
            try:
                self.plugin.consolidate(session_id="sleep-time-worker")
            except Exception:
                pass

    @property
    def address(self) -> tuple[str, int]:
        if self._server is not None:
            h, p = self._server.server_address[:2]
            return str(h), int(p)
        return self.host, self.port

    def start(self, background: bool = False) -> tuple[str, int]:
        plugin = self.plugin
        daemon_ref = self
        stop_event = self._stop_event
        stop_event.clear()

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_cors_headers(self) -> None:
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header(
                    "Access-Control-Allow-Headers",
                    "Content-Type, X-DSH-Session-Id, Mcp-Session-Id, X-Request-Id, traceparent",
                )

            def _extract_request_id(
                self,
                qs: dict[str, list[str]],
                body: dict[str, Any] | None = None,
            ) -> str | None:
                candidates: list[Any] = []
                if body is not None:
                    candidates.append(body.get("request_id"))
                candidates.append(qs.get("request_id", [None])[0])
                candidates.append(self.headers.get("X-Request-Id"))
                for raw in candidates:
                    if raw is not None:
                        val = str(raw).strip()
                        if val:
                            return val
                return None

            def _extract_session_id(
                self,
                qs: dict[str, list[str]],
                body: dict[str, Any] | None = None,
            ) -> str | None:
                candidates: list[Any] = []
                if body is not None:
                    candidates.append(body.get("session_id"))
                candidates.append(qs.get("session_id", [None])[0])
                candidates.append(self.headers.get("X-DSH-Session-Id"))
                candidates.append(self.headers.get("Mcp-Session-Id"))
                for raw in candidates:
                    if raw is not None:
                        val = str(raw).strip()
                        if val:
                            return val
                return None

            def _send_json(self, status: int, payload: Any) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_html(self, status: int, html: str) -> None:
                body = html.encode("utf-8")
                self.send_response(status)
                self._send_cors_headers()
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0:
                    return {}
                raw = self.rfile.read(length).decode("utf-8")
                return json.loads(raw) if raw.strip() else {}

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(HTTPStatus.NO_CONTENT)
                self._send_cors_headers()
                self.end_headers()

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)
                session_id = self._extract_session_id(qs)
                try:
                    if parsed.path in {"/", "/ui"}:
                        default_view = qs.get("view", ["flow"])[0]
                        self._send_html(HTTPStatus.OK, render_flow_ui_html(default_view=default_view))
                    elif parsed.path == "/graph3d":
                        self._send_html(HTTPStatus.OK, render_flow_ui_html(default_view="graph3d"))
                    elif parsed.path == "/graph-data":
                        scope = qs.get("scope", [None])[0]
                        project_id = qs.get("project_id", [None])[0]
                        inc_inv_raw = str(qs.get("include_invalidated", ["0"])[0]).strip().lower()
                        include_invalidated = inc_inv_raw in {"1", "true", "yes"}
                        max_nodes = int(qs.get("max_nodes", ["320"])[0])
                        self._send_json(
                            HTTPStatus.OK,
                            plugin.export_graph_data(
                                scope=scope,
                                project_id=project_id,
                                include_invalidated=include_invalidated,
                                max_nodes=max_nodes,
                            ),
                        )
                    elif parsed.path == "/health":
                        self._send_json(HTTPStatus.OK, {"status": "ok", "version": "0.3.0"})
                    elif parsed.path == "/settings":
                        self._send_json(HTTPStatus.OK, plugin.get_settings())
                    elif parsed.path == "/token-usage":
                        self._send_json(HTTPStatus.OK, plugin.get_token_usage())
                    elif parsed.path == "/projects":
                        drift = plugin.ensure_directory_freshness(ttl_seconds=5.0)
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "projects": plugin.list_projects(),
                                "workspace_directories": plugin.list_workspace_directories(),
                                "coverage": plugin.get_coverage_summary(),
                                "drift": drift,
                            },
                        )
                    elif parsed.path == "/directories/locate":
                        q = qs.get("q", [""])[0]
                        proj = qs.get("project", [None])[0]
                        top_k = int(qs.get("top_k", ["8"])[0])
                        force_raw = str(qs.get("force_check", ["0"])[0]).strip().lower()
                        force_check = force_raw in {"1", "true", "yes"}
                        self._send_json(
                            HTTPStatus.OK,
                            plugin.locate_directories(
                                q,
                                project=proj,
                                top_k=top_k,
                                check_drift=True,
                                force_check=force_check,
                            ),
                        )
                    elif parsed.path == "/directories/tree":
                        target = qs.get("target", [None])[0]
                        max_depth = int(qs.get("max_depth", ["3"])[0])
                        max_dirs = int(qs.get("max_dirs", ["60"])[0])
                        inc_f_raw = str(qs.get("include_files", ["1"])[0]).strip().lower()
                        include_files = inc_f_raw not in {"0", "false", "no"}
                        force_raw = str(qs.get("force_check", ["0"])[0]).strip().lower()
                        force_check = force_raw in {"1", "true", "yes"}
                        self._send_json(
                            HTTPStatus.OK,
                            plugin.build_directory_tree(
                                target=target,
                                max_depth=max_depth,
                                max_dirs=max_dirs,
                                include_files=include_files,
                                check_drift=True,
                                force_check=force_check,
                            ),
                        )
                    elif parsed.path == "/preferences":
                        self._send_json(HTTPStatus.OK, {"preferences": plugin.list_preferences()})
                    elif parsed.path == "/memories":
                        limit = int(qs.get("limit", ["50"])[0])
                        kind = qs.get("kind", [None])[0]
                        layer = qs.get("layer", [None])[0]
                        day = qs.get("day", [None])[0]
                        self._send_json(
                            HTTPStatus.OK,
                            plugin.list_memories(limit=limit, event_kind=kind, memory_layer=layer, day=day),
                        )
                    elif parsed.path == "/procedural":
                        limit = int(qs.get("limit", ["20"])[0])
                        self._send_json(HTTPStatus.OK, {"playbooks": plugin.list_procedural_playbooks(limit=limit)})
                    elif parsed.path == "/foresight":
                        limit = int(qs.get("limit", ["20"])[0])
                        self._send_json(HTTPStatus.OK, {"foresight": plugin.list_foresight_items(limit=limit)})
                    elif parsed.path == "/memory-index":
                        self._send_json(HTTPStatus.OK, plugin.export_memory_index_markdown(write_to_disk=False))
                    elif parsed.path == "/event-log":
                        limit = int(qs.get("limit", ["50"])[0])
                        self._send_json(HTTPStatus.OK, {"events": plugin.list_event_log(limit=limit)})
                    elif parsed.path == "/resources":
                        self._send_json(HTTPStatus.OK, {"resources": plugin.list_mcp_resources()})
                    elif parsed.path == "/resources/read":
                        uri = qs.get("uri", [""])[0]
                        self._send_json(HTTPStatus.OK, plugin.read_mcp_resource(uri))
                    elif parsed.path == "/recall-audit":
                        limit = int(qs.get("limit", ["30"])[0])
                        self._send_json(HTTPStatus.OK, {"audit": plugin.list_recall_audit(limit=limit)})
                    elif parsed.path == "/bundle/export":
                        out_path = qs.get("out", [None])[0]
                        self._send_json(HTTPStatus.OK, plugin.export_portable_bundle(output_path=out_path))
                    elif parsed.path == "/status":
                        self._send_json(HTTPStatus.OK, plugin.get_execution_status(session_id=session_id))
                    elif parsed.path == "/traces":
                        run_id = qs.get("run_id", [None])[0]
                        if run_id:
                            run = plugin.get_execution_run(run_id)
                            self._send_json(HTTPStatus.OK, run if run else {"found": False, "run_id": run_id})
                        else:
                            limit = int(qs.get("limit", ["30"])[0])
                            self._send_json(
                                HTTPStatus.OK,
                                {
                                    "session_id": session_id,
                                    "runs": plugin.list_execution_runs(limit=limit, session_id=session_id),
                                },
                            )
                    elif parsed.path == "/events":
                        self._stream_sse(session_id=session_id)
                    elif parsed.path == "/stats":
                        self._send_json(HTTPStatus.OK, plugin.get_stats())
                    elif parsed.path == "/days":
                        day = qs.get("day", [None])[0]
                        if day:
                            ds = plugin.get_day(day)
                            self._send_json(HTTPStatus.OK, ds.to_dict() if ds else {"found": False})
                        else:
                            self._send_json(HTTPStatus.OK, [d.to_dict() for d in plugin.list_days()])
                    elif parsed.path == "/detail":
                        event_id = qs.get("event_id", [""])[0]
                        ctx_lines = int(qs.get("context_lines", ["3"])[0])
                        self._send_json(HTTPStatus.OK, plugin.fetch_event_detail(event_id, context_lines=ctx_lines))
                    elif parsed.path == "/export-graph":
                        scope = qs.get("scope", [None])[0]
                        self._send_json(HTTPStatus.OK, {"mermaid": plugin.export_mermaid(scope=scope)})
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {parsed.path}"})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

            def _stream_sse(self, session_id: str | None = None) -> None:
                hub = plugin.container.trace_hub
                sub_q = hub.subscribe(session_id=session_id)
                self.send_response(HTTPStatus.OK)
                self._send_cors_headers()
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                try:
                    initial = {
                        "event": "snapshot",
                        "session_id": session_id,
                        "runs": hub.list_runs(limit=25, session_id=session_id),
                        "status": hub.get_status(session_id=session_id),
                    }
                    self.wfile.write(f"data: {json.dumps(initial, ensure_ascii=False)}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    while not stop_event.is_set():
                        try:
                            msg = sub_q.get(timeout=2.0)
                            self.wfile.write(f"data: {json.dumps(msg, ensure_ascii=False)}\n\n".encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": heartbeat\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    hub.unsubscribe(sub_q)

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)
                try:
                    body = self._read_json()
                    session_id = self._extract_session_id(qs, body)
                    request_id = self._extract_request_id(qs, body)
                    traceparent = (
                        self.headers.get("traceparent")
                        or self.headers.get("Traceparent")
                        or body.get("traceparent")
                    )
                    step_delay_ms = int(body.get("step_delay_ms", 0))

                    if parsed.path == "/cancel":
                        cancelled = plugin.cancel_execution(
                            run_id=body.get("run_id") or qs.get("run_id", [None])[0],
                            request_id=body.get("request_id") or qs.get("request_id", [None])[0] or self.headers.get("X-Request-Id"),
                            session_id=body.get("session_id") or qs.get("session_id", [None])[0],
                            reason=str(body.get("reason") or "http_cancel"),
                        )
                        self._send_json(
                            HTTPStatus.OK,
                            {"cancelled_run_ids": cancelled, "count": len(cancelled)},
                        )
                        return

                    token = CancellationToken()
                    if parsed.path == "/sync":
                        daemon_ref._touch_activity(mark_dirty=True)
                        self._send_json(
                            HTTPStatus.OK,
                            plugin.sync(
                                force=bool(body.get("force", False)),
                                session_id=session_id,
                                request_id=request_id,
                                traceparent=traceparent,
                                cancel_token=token,
                                step_delay_ms=step_delay_ms,
                            ),
                        )
                    elif parsed.path in {"/consolidate", "/sleep-consolidate"}:
                        self._send_json(
                            HTTPStatus.OK,
                            plugin.consolidate(
                                session_id=session_id,
                                request_id=request_id,
                                traceparent=traceparent,
                                cancel_token=token,
                                step_delay_ms=step_delay_ms,
                            ).to_dict(),
                        )
                    elif parsed.path == "/settings/data-dir":
                        res = plugin.update_data_dir(
                            body.get("plugin_data_dir"),
                            migrate_existing=bool(body.get("migrate_existing", True)),
                        )
                        self._send_json(HTTPStatus.OK, res)
                    elif parsed.path == "/token-usage/record":
                        res = plugin.record_token_usage(
                            layer=str(body.get("layer") or "other"),
                            input_tokens=int(body.get("input_tokens", 0) or 0),
                            output_tokens=int(body.get("output_tokens", 0) or 0),
                            cache_read_tokens=int(body.get("cache_read_tokens", 0) or 0),
                            cache_write_tokens=int(body.get("cache_write_tokens", 0) or 0),
                            total_tokens=int(body.get("total_tokens", 0) or 0),
                            model=body.get("model"),
                            session_id=session_id,
                        )
                        self._send_json(HTTPStatus.OK, res)
                    elif parsed.path == "/token-usage/reset":
                        self._send_json(HTTPStatus.OK, plugin.reset_token_usage())
                    elif parsed.path == "/watch-roots/register":
                        res = plugin.register_watch_root(str(body.get("path") or ""))
                        self._send_json(HTTPStatus.OK, res)
                    elif parsed.path == "/memories/update":
                        res = plugin.update_memory_event(
                            str(body.get("event_id") or ""),
                            title=body.get("title"),
                            summary=body.get("summary"),
                            event_kind=body.get("event_kind"),
                            decisions=body.get("decisions"),
                            pitfalls=body.get("pitfalls"),
                        )
                        self._send_json(HTTPStatus.OK, res)
                    elif parsed.path == "/memories/delete":
                        res = plugin.delete_memory_event(str(body.get("event_id") or ""))
                        self._send_json(HTTPStatus.OK, res)
                    elif parsed.path == "/directories/check-drift":
                        force_flag = bool(body.get("force", True))
                        ttl = float(body.get("ttl_seconds", 0.0 if force_flag else 5.0))
                        self._send_json(
                            HTTPStatus.OK,
                            plugin.ensure_directory_freshness(ttl_seconds=ttl, force=force_flag),
                        )
                    elif parsed.path == "/bundle/import":
                        if "bundle" in body and isinstance(body["bundle"], dict):
                            res = plugin.import_portable_bundle(body["bundle"])
                        elif body.get("path"):
                            res = plugin.import_portable_bundle(str(body["path"]))
                        else:
                            raise ValueError("Provide either 'path' or 'bundle' JSON object")
                        self._send_json(HTTPStatus.OK, res)
                    elif parsed.path == "/push-context":
                        daemon_ref._touch_activity(mark_dirty=False)
                        drift = plugin.ensure_directory_freshness(ttl_seconds=5.0)
                        res = plugin.query(
                            query=str(body["query"]),
                            session_id=session_id,
                            request_id=request_id,
                            traceparent=traceparent,
                            cancel_token=token,
                            cwd=body.get("cwd"),
                            active_project=body.get("active_project"),
                            as_of=body.get("as_of"),
                            include_invalidated=bool(body.get("include_invalidated", False)),
                            hydrate=bool(body.get("hydrate", False)),
                            top_k=int(body.get("top_k", 8)),
                            force_strategy=body.get("force_strategy"),
                            step_delay_ms=step_delay_ms,
                        )
                        all_days = plugin.list_days()
                        substantive_days = [d for d in all_days if d.events]
                        empty_filtered_days = [d.day for d in all_days if not d.events and d.record_count > 0]
                        days_overview = [
                            {
                                "day": d.day,
                                "event_count": len(d.events),
                                "overview": d.overview[:140],
                            }
                            for d in substantive_days[:24]
                        ]
                        day_events: list[dict[str, Any]] = []
                        for d in substantive_days[:24]:
                            for ev in sorted(d.events, key=lambda x: x.occurred_at):
                                day_events.append(
                                    {
                                        "event_id": ev.event_id,
                                        "day": ev.day,
                                        "occurred_at": ev.occurred_at,
                                        "event_kind": ev.event_kind,
                                        "source_origin": ev.source_origin,
                                        "title": ev.title,
                                        "summary": ev.summary[:180],
                                        "pitfalls": ev.pitfalls[:2],
                                        "process_steps": ev.process_steps[:2],
                                        "related_paths": ev.related_paths[:2],
                                    }
                                )
                                if len(day_events) >= 32:
                                    break
                            if len(day_events) >= 32:
                                break
                        cov_summary = plugin.get_coverage_summary()
                        coverage = {
                            "total_events": cov_summary["total_events"],
                            "indexed_days": cov_summary["substantive_days"],
                            "earliest_day": cov_summary["earliest_day"],
                            "latest_day": cov_summary["latest_day"],
                            "empty_days_filtered": cov_summary["filtered_only_days"],
                            "projects_count": cov_summary["projects_count"],
                            "active_directories": cov_summary["active_directories"],
                            "workspace_files_detected": cov_summary["workspace_files_detected"],
                            "is_cold_start": cov_summary["is_cold_start"],
                            "has_workspace_inventory": cov_summary["has_workspace_inventory"],
                            "coverage_note": cov_summary["coverage_note"],
                            "coverage_warning": cov_summary["coverage_warning"],
                            "recent_recalls_count": len(plugin.list_recall_audit(limit=20)),
                        }
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "query_result": res.to_dict(),
                                "days_overview": days_overview,
                                "day_events": day_events,
                                "projects": plugin.list_projects()[:12],
                                "workspace_directories": plugin.list_workspace_directories()[:12],
                                "preferences": plugin.list_preferences()[:12],
                                "procedural": plugin.list_procedural_playbooks(limit=6),
                                "foresight": plugin.list_foresight_items(limit=6),
                                "scoped_rules": plugin.get_scoped_rules_for_cwd(body.get("cwd")),
                                "coverage": coverage,
                                "drift": drift,
                            },
                        )
                    elif parsed.path == "/query":
                        res = plugin.query(
                            query=str(body["query"]),
                            session_id=session_id,
                            request_id=request_id,
                            traceparent=traceparent,
                            cancel_token=token,
                            cwd=body.get("cwd"),
                            active_project=body.get("active_project"),
                            as_of=body.get("as_of"),
                            include_invalidated=bool(body.get("include_invalidated", False)),
                            hydrate=bool(body.get("hydrate", False)),
                            top_k=int(body.get("top_k", 8)),
                            force_strategy=body.get("force_strategy"),
                            step_delay_ms=step_delay_ms,
                        )
                        self._send_json(HTTPStatus.OK, res.to_dict())
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {parsed.path}"})
                except OperationCancelledError as exc:
                    self._send_json(
                        499,
                        {
                            "cancelled": True,
                            "stage": exc.stage,
                            "policy": exc.policy,
                            "reason": exc.reason,
                            "partial_result": exc.partial_result,
                        },
                    )
                except (KeyError, ValueError, IsolationError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        self._server = _QuietThreadingHTTPServer((self.host, self.port), _Handler)
        if self.idle_sleep_seconds > 0.0:
            self._sleep_thread = threading.Thread(
                target=self._sleep_worker,
                name="dsh-memgraph-sleep-time",
                daemon=True,
            )
            self._sleep_thread.start()
        if background:
            self._thread = threading.Thread(
                target=self._server.serve_forever,
                name="dsh-memgraph-http-daemon",
                daemon=True,
            )
            self._thread.start()
        else:
            self._server.serve_forever()
        return self.address

    def stop(self) -> None:
        self._stop_event.set()
        self.plugin.cancel_all(reason="daemon_shutdown")
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
        if self._sleep_thread is not None:
            self._sleep_thread.join(timeout=2.0)
            self._sleep_thread = None
