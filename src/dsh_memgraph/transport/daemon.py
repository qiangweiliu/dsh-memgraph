"""L5B: Lightweight local HTTP Daemon with real-time SSE telemetry & embedded Flow UI (/ui)."""

from __future__ import annotations

import json
import queue
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from dsh_memgraph.app.plugin import DshMemGraphPlugin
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
    ) -> None:
        self.plugin = plugin
        self.host = host or plugin.config.daemon.host
        self.port = port if port is not None else plugin.config.daemon.port
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    @property
    def address(self) -> tuple[str, int]:
        if self._server is not None:
            h, p = self._server.server_address[:2]
            return str(h), int(p)
        return self.host, self.port

    def start(self, background: bool = False) -> tuple[str, int]:
        plugin = self.plugin
        stop_event = self._stop_event
        stop_event.clear()

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_cors_headers(self) -> None:
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")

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
                try:
                    if parsed.path in {"/", "/ui"}:
                        self._send_html(HTTPStatus.OK, render_flow_ui_html())
                    elif parsed.path == "/health":
                        self._send_json(HTTPStatus.OK, {"status": "ok", "version": "0.2.0"})
                    elif parsed.path == "/status":
                        self._send_json(HTTPStatus.OK, plugin.get_execution_status())
                    elif parsed.path == "/traces":
                        run_id = qs.get("run_id", [None])[0]
                        if run_id:
                            run = plugin.get_execution_run(run_id)
                            self._send_json(HTTPStatus.OK, run if run else {"found": False, "run_id": run_id})
                        else:
                            limit = int(qs.get("limit", ["30"])[0])
                            self._send_json(HTTPStatus.OK, {"runs": plugin.list_execution_runs(limit=limit)})
                    elif parsed.path == "/events":
                        self._stream_sse()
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

            def _stream_sse(self) -> None:
                hub = plugin.container.trace_hub
                sub_q = hub.subscribe()
                self.send_response(HTTPStatus.OK)
                self._send_cors_headers()
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                try:
                    initial = {"event": "snapshot", "runs": hub.list_runs(limit=25), "status": hub.get_status()}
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
                try:
                    body = self._read_json()
                    step_delay_ms = int(body.get("step_delay_ms", 0))
                    if parsed.path == "/sync":
                        self._send_json(
                            HTTPStatus.OK,
                            plugin.sync(force=bool(body.get("force", False)), step_delay_ms=step_delay_ms),
                        )
                    elif parsed.path == "/consolidate":
                        self._send_json(
                            HTTPStatus.OK,
                            plugin.consolidate(step_delay_ms=step_delay_ms).to_dict(),
                        )
                    elif parsed.path == "/query":
                        res = plugin.query(
                            query=str(body["query"]),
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
                except KeyError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Missing required field: {exc}"})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        self._server = _QuietThreadingHTTPServer((self.host, self.port), _Handler)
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
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
