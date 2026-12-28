"""L5B: Zero-dependency stdio MCP Server transport (pure protocol codec, zero business logic)."""

from __future__ import annotations

import json
import sys
from typing import Any

from dsh_memgraph.app.plugin import DshMemGraphPlugin


SERVER_INFO = {"name": "dsh-memgraph", "version": "0.2.0"}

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
            "properties": {"force": {"type": "boolean", "default": False}},
        },
    },
    {
        "name": "memory_consolidate",
        "description": "Run L2C background consolidation (entity alias resolution, community summaries, edge decay).",
        "inputSchema": {"type": "object", "properties": {}},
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
    """Thin JSON-RPC 2.0 over stdio adapter delegating all operations to DshMemGraphPlugin."""

    def __init__(self, plugin: DshMemGraphPlugin) -> None:
        self.plugin = plugin

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = msg.get("method")
        msg_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            return self._result(
                msg_id,
                {
                    "protocolVersion": params.get("protocolVersion", "2024-11-05"),
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                },
            )
        if method == "notifications/initialized":
            return None
        if method == "ping":
            return self._result(msg_id, {})
        if method == "tools/list":
            return self._result(msg_id, {"tools": TOOLS_SCHEMA})
        if method == "tools/call":
            return self._handle_tool_call(msg_id, params)
        if msg_id is not None:
            return self._error(msg_id, -32601, f"Method not found: {method}")
        return None

    def _handle_tool_call(self, msg_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "memory_query":
                payload: Any = self.plugin.query(
                    query=str(args["query"]),
                    cwd=args.get("cwd"),
                    active_project=args.get("active_project"),
                    as_of=args.get("as_of"),
                    include_invalidated=bool(args.get("include_invalidated", False)),
                    hydrate=bool(args.get("hydrate", False)),
                    top_k=int(args.get("top_k", 8)),
                    force_strategy=args.get("force_strategy"),
                ).to_dict()
            elif name == "memory_sync":
                payload = self.plugin.sync(force=bool(args.get("force", False)))
            elif name == "memory_consolidate":
                payload = self.plugin.consolidate().to_dict()
            elif name == "memory_detail":
                payload = self.plugin.fetch_event_detail(
                    event_id=str(args["event_id"]),
                    context_lines=int(args.get("context_lines", 3)),
                )
            elif name == "memory_days":
                day = args.get("day")
                if day:
                    ds = self.plugin.get_day(str(day))
                    payload = ds.to_dict() if ds else {"found": False, "day": day}
                else:
                    payload = [d.to_dict() for d in self.plugin.list_days()]
            elif name == "memory_graph_stats":
                payload = {"stats": self.plugin.get_stats()}
                if args.get("include_mermaid"):
                    payload["mermaid"] = self.plugin.export_mermaid(scope=args.get("scope"))
            else:
                return self._error(msg_id, -32602, f"Unknown tool: {name}")

            return self._result(
                msg_id,
                {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}]},
            )
        except Exception as exc:
            return self._result(
                msg_id,
                {"isError": True, "content": [{"type": "text", "text": f"Tool error: {exc}"}]},
            )

    def serve_forever(self) -> None:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            resp = self.handle_message(msg)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()

    @staticmethod
    def _result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    @staticmethod
    def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}
