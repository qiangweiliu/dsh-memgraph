"""L5B: Lightweight local HTTP Daemon so multiple dsh sessions share one watcher & graph."""

from __future__ import annotations

import json
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from dsh_memgraph.app.plugin import DshMemGraphPlugin


class LocalHTTPDaemon:
    """Thin localhost JSON HTTP server delegating directly to DshMemGraphPlugin."""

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

    @property
    def address(self) -> tuple[str, int]:
        if self._server is not None:
            h, p = self._server.server_address[:2]
            return str(h), int(p)
        return self.host, self.port

    def start(self, background: bool = False) -> tuple[str, int]:
        plugin = self.plugin

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, status: int, payload: Any) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0:
                    return {}
                raw = self.rfile.read(length).decode("utf-8")
                return json.loads(raw) if raw.strip() else {}

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)
                try:
                    if parsed.path == "/health":
                        self._send_json(HTTPStatus.OK, {"status": "ok", "version": "0.2.0"})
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

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                try:
                    body = self._read_json()
                    if parsed.path == "/sync":
                        self._send_json(HTTPStatus.OK, plugin.sync(force=bool(body.get("force", False))))
                    elif parsed.path == "/consolidate":
                        self._send_json(HTTPStatus.OK, plugin.consolidate().to_dict())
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
                        )
                        self._send_json(HTTPStatus.OK, res.to_dict())
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {parsed.path}"})
                except KeyError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Missing required field: {exc}"})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        self._server = ThreadingHTTPServer((self.host, self.port), _Handler)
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
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
