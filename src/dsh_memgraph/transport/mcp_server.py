"""L5B: Zero-dependency stdio MCP Server transport with standard `notifications/cancelled` support."""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, TextIO

from dsh_memgraph.app.plugin import DshMemGraphPlugin
from dsh_memgraph.domain.cancellation import CancellationToken
from dsh_memgraph.domain.exceptions import OperationCancelledError


SERVER_INFO = {"name": "dsh-memgraph", "version": "0.3.0"}

TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "memory_query",
        "description": (
            "Query dsh memory through L4 Arbitration & RRF Multi-Arm Retrieval (Local/Global PPR + FTS5 + Vector). "
            "Supports bi-temporal time-travel (as_of / include_invalidated) and on-demand provenance hydration."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "session_id": {"type": "string", "description": "Optional DSH session identifier for UI trace isolation"},
                "cwd": {"type": "string"},
                "active_project": {"type": "string"},
                "as_of": {"type": "string", "description": "Optional ISO timestamp for bi-temporal time-travel"},
                "include_invalidated": {"type": "boolean", "default": False},
                "hydrate": {"type": "boolean", "default": False},
                "top_k": {"type": "integer", "default": 8},
                "force_strategy": {"type": "string", "enum": ["local", "global", "hybrid_escalate"]},
            },
            "required": ["query"],
        },
    },
    {
        "name": "memory_sync",
        "description": "Trigger incremental L1 directory & daily summarization sync + L2A delta graph updates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "default": False},
                "session_id": {"type": "string"},
            },
        },
    },
    {
        "name": "memory_consolidate",
        "description": "Run L2C background consolidation (entity alias resolution, community summaries, edge decay).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
            },
        },
    },
    {
        "name": "memory_detail",
        "description": "Follow an event's provenance pointers back to dsh's read-only raw local memory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "event_id": {"type": "string"},
                "context_lines": {"type": "integer", "default": 3},
            },
            "required": ["event_id"],
        },
    },
    {
        "name": "memory_days",
        "description": "List daily summaries and key events (optionally filtered to one YYYY-MM-DD day).",
        "inputSchema": {
            "type": "object",
            "properties": {"day": {"type": "string"}},
        },
    },
    {
        "name": "memory_locate_dir",
        "description": (
            "Locate directories across all tracked workspaces/projects by natural-language query, filename, "
            "role, or historical task. Automatically detects out-of-band external filesystem modifications "
            "via Stat-Merkle fingerprints and rescans drifted roots before returning results."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "project": {"type": "string"},
                "top_k": {"type": "integer", "default": 8},
                "force_check": {"type": "boolean", "default": False},
            },
            "required": ["query"],
        },
    },
    {
        "name": "memory_dir_tree",
        "description": (
            "Build a compact indented directory map (Tree-as-a-Map) with semantic role tags and notable files, "
            "automatically checking for out-of-band external modifications before rendering."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string"},
                "max_depth": {"type": "integer", "default": 3},
                "max_dirs": {"type": "integer", "default": 60},
                "include_files": {"type": "boolean", "default": True},
                "force_check": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "memory_graph_stats",
        "description": "Return bi-temporal graph statistics and optional Mermaid diagram.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_mermaid": {"type": "boolean", "default": False},
                "scope": {"type": "string", "enum": ["local", "global"]},
            },
        },
    },
]


class StdioMCPServer:
    """Thin JSON-RPC 2.0 over stdio adapter with MCP `notifications/cancelled` handling.

    Supports two execution modes:
    1. Embedded mode (`plugin=...`): invokes an in-process `DshMemGraphPlugin`.
    2. Shared-Daemon proxy mode (`daemon_url="http://127.0.0.1:18765"`): forwards every
       MCP tool call and cancellation signal over localhost HTTP to a single shared `LocalHTTPDaemon`.
    """

    def __init__(
        self,
        plugin: DshMemGraphPlugin | None = None,
        *,
        daemon_url: str | None = None,
        default_session_id: str | None = None,
        http_timeout: float = 30.0,
    ) -> None:
        if plugin is None and not daemon_url:
            raise ValueError("StdioMCPServer requires either `plugin` or `daemon_url`.")
        self.plugin = plugin
        self.daemon_url = daemon_url.rstrip("/") if daemon_url else None
        self.default_session_id = default_session_id.strip() if default_session_id else None
        self.http_timeout = http_timeout
        self._inflight_lock = threading.Lock()
        self._inflight: dict[str, CancellationToken] = {}
        self._subscriptions: set[str] = set()
        self._stdout_lock = threading.Lock()

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = msg.get("method")
        msg_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            return self._result(
                msg_id,
                {
                    "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                    "capabilities": {
                        "tools": {},
                        "resources": {"subscribe": True, "listChanged": True},
                    },
                    "serverInfo": SERVER_INFO,
                },
            )
        if method == "notifications/initialized":
            return None
        if method == "notifications/cancelled":
            self._handle_cancelled_notification(params)
            return None
        if method == "ping":
            return self._result(msg_id, {})
        if method == "resources/list":
            return self._handle_resources_list(msg_id)
        if method == "resources/read":
            return self._handle_resources_read(msg_id, params)
        if method == "resources/subscribe":
            uri = str(params.get("uri") or "").strip()
            if not uri:
                return self._error(msg_id, -32602, "uri is required")
            self._subscriptions.add(uri)
            return self._result(msg_id, {"subscribed": True, "uri": uri})
        if method == "resources/unsubscribe":
            uri = str(params.get("uri") or "").strip()
            self._subscriptions.discard(uri)
            return self._result(msg_id, {"unsubscribed": True, "uri": uri})
        if method == "tools/list":
            return self._result(msg_id, {"tools": TOOLS_SCHEMA})
        if method == "tools/call":
            return self._handle_tool_call(msg_id, params)
        if msg_id is not None:
            return self._error(msg_id, -32601, f"Method not found: {method}")
        return None

    def _handle_resources_list(self, msg_id: Any) -> dict[str, Any]:
        try:
            if self.daemon_url:
                resp = self._http_request("GET", "/resources")
                resources = resp.get("resources", []) if isinstance(resp, dict) else []
            else:
                assert self.plugin is not None
                resources = self.plugin.list_mcp_resources()
            return self._result(msg_id, {"resources": resources})
        except Exception as exc:
            return self._error(msg_id, -32603, f"Failed to list resources: {exc}")

    def _handle_resources_read(self, msg_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        uri = str(params.get("uri") or "").strip()
        if not uri:
            return self._error(msg_id, -32602, "Missing resource uri")
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        traceparent = str(meta.get("traceparent") or "").strip() or None
        try:
            if self.daemon_url:
                qs = urllib.parse.urlencode({"uri": uri})
                item = self._http_request("GET", f"/resources/read?{qs}", traceparent=traceparent)
            else:
                assert self.plugin is not None
                item = self.plugin.read_mcp_resource(uri)
            return self._result(msg_id, {"contents": [item]})
        except Exception as exc:
            return self._error(msg_id, -32602, str(exc))

    def _handle_cancelled_notification(self, params: dict[str, Any]) -> None:
        """Per MCP spec: cancel matching in-flight request; ignore unknown/finished IDs; never respond."""
        req_id = params.get("requestId")
        if req_id is None:
            return
        key = str(req_id)
        reason = str(params.get("reason") or "mcp_cancelled")
        with self._inflight_lock:
            token = self._inflight.get(key)
        if token is not None:
            token.cancel(reason)
        if self.daemon_url:
            try:
                self._http_request(
                    "POST",
                    "/cancel",
                    body={"request_id": key, "reason": reason},
                    timeout=3.0,
                )
            except Exception:
                pass

    def _resolve_session_id(self, args: dict[str, Any]) -> str | None:
        raw = args.get("session_id") or self.default_session_id
        if raw is None:
            return None
        val = str(raw).strip()
        return val or None

    def _http_request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        session_id: str | None = None,
        request_id: str | None = None,
        traceparent: str | None = None,
        timeout: float | None = None,
    ) -> Any:
        assert self.daemon_url is not None
        url = f"{self.daemon_url}{path}"
        headers: dict[str, str] = {"Accept": "application/json"}
        if session_id:
            headers["X-DSH-Session-Id"] = session_id
        if request_id:
            headers["X-Request-Id"] = request_id
        if traceparent:
            headers["traceparent"] = traceparent
        data: bytes | None = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.http_timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            if exc.code == 499:
                info: dict[str, Any] = {}
                try:
                    info = json.loads(exc.read().decode("utf-8"))
                except Exception:
                    pass
                finally:
                    exc.close()
                raise OperationCancelledError(
                    stage=str(info.get("stage", "")),
                    reason=str(info.get("reason", "daemon_cancelled")),
                    policy=str(info.get("policy", "immediate_abort")),
                    partial_result=info.get("partial_result"),
                ) from exc
            raise

    def _dispatch_via_daemon(
        self,
        name: str,
        args: dict[str, Any],
        session_id: str | None,
        request_id: str | None,
        traceparent: str | None = None,
    ) -> Any:
        if name == "memory_query":
            payload: dict[str, Any] = {
                "query": str(args["query"]),
                "cwd": args.get("cwd"),
                "active_project": args.get("active_project"),
                "as_of": args.get("as_of"),
                "include_invalidated": bool(args.get("include_invalidated", False)),
                "hydrate": bool(args.get("hydrate", False)),
                "top_k": int(args.get("top_k", 8)),
                "force_strategy": args.get("force_strategy"),
                "step_delay_ms": int(args.get("step_delay_ms", 0)),
            }
            if session_id:
                payload["session_id"] = session_id
            if request_id:
                payload["request_id"] = request_id
            return self._http_request(
                "POST", "/query", body=payload, session_id=session_id, request_id=request_id, traceparent=traceparent
            )

        if name == "memory_sync":
            payload = {
                "force": bool(args.get("force", False)),
                "step_delay_ms": int(args.get("step_delay_ms", 0)),
            }
            if session_id:
                payload["session_id"] = session_id
            if request_id:
                payload["request_id"] = request_id
            return self._http_request("POST", "/sync", body=payload, session_id=session_id, request_id=request_id)

        if name == "memory_consolidate":
            payload = {"step_delay_ms": int(args.get("step_delay_ms", 0))}
            if session_id:
                payload["session_id"] = session_id
            if request_id:
                payload["request_id"] = request_id
            return self._http_request(
                "POST", "/consolidate", body=payload, session_id=session_id, request_id=request_id
            )

        if name == "memory_detail":
            qs = urllib.parse.urlencode(
                {
                    "event_id": str(args["event_id"]),
                    "context_lines": int(args.get("context_lines", 3)),
                }
            )
            return self._http_request("GET", f"/detail?{qs}", session_id=session_id, request_id=request_id)

        if name == "memory_days":
            day = args.get("day")
            if day:
                qs = urllib.parse.urlencode({"day": str(day)})
                return self._http_request("GET", f"/days?{qs}", session_id=session_id, request_id=request_id)
            return self._http_request("GET", "/days", session_id=session_id, request_id=request_id)

        if name == "memory_locate_dir":
            params: dict[str, Any] = {
                "q": str(args.get("query", "")),
                "top_k": int(args.get("top_k", 8)),
            }
            if args.get("project"):
                params["project"] = str(args["project"])
            if args.get("force_check"):
                params["force_check"] = "1"
            qs = urllib.parse.urlencode(params)
            return self._http_request("GET", f"/directories/locate?{qs}", session_id=session_id, request_id=request_id)

        if name == "memory_dir_tree":
            params = {
                "max_depth": int(args.get("max_depth", 3)),
                "max_dirs": int(args.get("max_dirs", 60)),
                "include_files": "0" if args.get("include_files") is False else "1",
            }
            if args.get("target"):
                params["target"] = str(args["target"])
            if args.get("force_check"):
                params["force_check"] = "1"
            qs = urllib.parse.urlencode(params)
            return self._http_request("GET", f"/directories/tree?{qs}", session_id=session_id, request_id=request_id)

        if name == "memory_graph_stats":
            result: dict[str, Any] = {
                "stats": self._http_request("GET", "/stats", session_id=session_id, request_id=request_id)
            }
            if args.get("include_mermaid"):
                scope = args.get("scope")
                qs = f"?{urllib.parse.urlencode({'scope': scope})}" if scope else ""
                mermaid_resp = self._http_request("GET", f"/export-graph{qs}", session_id=session_id, request_id=request_id)
                result["mermaid"] = mermaid_resp.get("mermaid", "")
            return result

        raise KeyError(f"Unknown tool: {name}")

    def _dispatch_embedded(
        self,
        name: str,
        args: dict[str, Any],
        session_id: str | None,
        request_id: str | None,
        cancel_token: CancellationToken,
        traceparent: str | None = None,
    ) -> Any:
        assert self.plugin is not None
        step_delay_ms = int(args.get("step_delay_ms", 0))
        if name == "memory_query":
            return self.plugin.query(
                query=str(args["query"]),
                session_id=session_id,
                request_id=request_id,
                traceparent=traceparent,
                cancel_token=cancel_token,
                cwd=args.get("cwd"),
                active_project=args.get("active_project"),
                as_of=args.get("as_of"),
                include_invalidated=bool(args.get("include_invalidated", False)),
                hydrate=bool(args.get("hydrate", False)),
                top_k=int(args.get("top_k", 8)),
                force_strategy=args.get("force_strategy"),
                step_delay_ms=step_delay_ms,
            ).to_dict()
        if name == "memory_sync":
            return self.plugin.sync(
                force=bool(args.get("force", False)),
                session_id=session_id,
                request_id=request_id,
                traceparent=traceparent,
                cancel_token=cancel_token,
                step_delay_ms=step_delay_ms,
            )
        if name == "memory_consolidate":
            return self.plugin.consolidate(
                session_id=session_id,
                request_id=request_id,
                traceparent=traceparent,
                cancel_token=cancel_token,
                step_delay_ms=step_delay_ms,
            ).to_dict()
        if name == "memory_detail":
            cancel_token.raise_if_cancelled("detail", policy="immediate_abort")
            return self.plugin.fetch_event_detail(
                event_id=str(args["event_id"]),
                context_lines=int(args.get("context_lines", 3)),
            )
        if name == "memory_days":
            cancel_token.raise_if_cancelled("days", policy="immediate_abort")
            day = args.get("day")
            if day:
                ds = self.plugin.get_day(str(day))
                return ds.to_dict() if ds else {"found": False, "day": day}
            return [d.to_dict() for d in self.plugin.list_days()]
        if name == "memory_locate_dir":
            cancel_token.raise_if_cancelled("locate_dir", policy="immediate_abort")
            return self.plugin.locate_directories(
                query=str(args.get("query", "")),
                project=args.get("project"),
                top_k=int(args.get("top_k", 8)),
                check_drift=True,
                force_check=bool(args.get("force_check", False)),
            )
        if name == "memory_dir_tree":
            cancel_token.raise_if_cancelled("dir_tree", policy="immediate_abort")
            return self.plugin.build_directory_tree(
                target=args.get("target"),
                max_depth=int(args.get("max_depth", 3)),
                max_dirs=int(args.get("max_dirs", 60)),
                include_files=bool(args.get("include_files", True)),
                check_drift=True,
                force_check=bool(args.get("force_check", False)),
            )
        if name == "memory_graph_stats":
            cancel_token.raise_if_cancelled("stats", policy="immediate_abort")
            payload: dict[str, Any] = {"stats": self.plugin.get_stats()}
            if args.get("include_mermaid"):
                payload["mermaid"] = self.plugin.export_mermaid(scope=args.get("scope"))
            return payload
        raise KeyError(f"Unknown tool: {name}")

    def _handle_tool_call(self, msg_id: Any, params: dict[str, Any]) -> dict[str, Any] | None:
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        known_tools = {t["name"] for t in TOOLS_SCHEMA}
        if name not in known_tools:
            return self._error(msg_id, -32602, f"Unknown tool: {name}")

        session_id = self._resolve_session_id(args)
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        traceparent = str(meta.get("traceparent") or "").strip() or None
        req_key = str(msg_id) if msg_id is not None else None
        token = CancellationToken()
        if req_key is not None:
            with self._inflight_lock:
                self._inflight[req_key] = token
        try:
            if self.daemon_url:
                payload = self._dispatch_via_daemon(name, args, session_id, req_key, traceparent=traceparent)
            else:
                payload = self._dispatch_embedded(name, args, session_id, req_key, token, traceparent=traceparent)
            if token.is_cancelled:
                # Per MCP spec: suppress stale result if cancelled concurrently before emitting
                return None
            return self._result(
                msg_id,
                {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}]},
            )
        except OperationCancelledError:
            # Per MCP spec: no JSON-RPC response is emitted for cancelled requests
            return None
        except Exception as exc:
            if token.is_cancelled:
                return None
            return self._result(
                msg_id,
                {"isError": True, "content": [{"type": "text", "text": f"Tool error: {exc}"}]},
            )
        finally:
            if req_key is not None:
                with self._inflight_lock:
                    self._inflight.pop(req_key, None)

    def serve_forever(
        self,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> None:
        """Read JSON-RPC messages concurrently so `notifications/cancelled` interrupts in-flight tools."""
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout
        workers: list[threading.Thread] = []

        def _write_resp(resp: dict[str, Any] | None) -> None:
            if resp is None:
                return
            with self._stdout_lock:
                try:
                    out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
                    out_stream.flush()
                except (BrokenPipeError, OSError, ValueError):
                    pass

        def _run_async(message: dict[str, Any]) -> None:
            _write_resp(self.handle_message(message))

        try:
            for raw_line in in_stream:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                method = msg.get("method")
                if method == "tools/call":
                    t = threading.Thread(target=_run_async, args=(msg,), daemon=True)
                    workers.append(t)
                    t.start()
                    workers = [w for w in workers if w.is_alive()]
                else:
                    _write_resp(self.handle_message(msg))
        except KeyboardInterrupt:
            pass
        finally:
            # Graceful teardown on stdin EOF / disconnect: cancel all in-flight tool requests
            with self._inflight_lock:
                active_tokens = list(self._inflight.values())
            for tok in active_tokens:
                tok.cancel("mcp_stream_closed")
            for w in workers:
                w.join(timeout=2.0)

    @staticmethod
    def _result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    @staticmethod
    def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}
