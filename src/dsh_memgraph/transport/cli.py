"""L5B: Thin CLI transport for dsh-memgraph v2."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from dsh_memgraph.app.plugin import DshMemGraphPlugin
from dsh_memgraph.domain.config import DirectoryConfig, MemGraphConfig
from dsh_memgraph.transport.daemon import LocalHTTPDaemon
from dsh_memgraph.transport.mcp_server import StdioMCPServer


DEFAULT_CONFIG_FILENAME = "dsh-memgraph.config.json"


def _load_config(config_path: str | None) -> MemGraphConfig:
    if config_path and Path(config_path).exists():
        return MemGraphConfig.load(config_path)
    default_file = Path(DEFAULT_CONFIG_FILENAME)
    if default_file.exists():
        return MemGraphConfig.load(default_file)
    return MemGraphConfig()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dsh-memgraph",
        description="dsh-memgraph v2: Hexagonal + CQRS bi-temporal knowledge-graph global memory plugin.",
    )
    parser.add_argument("--config", "-c", help=f"Path to config JSON (default: {DEFAULT_CONFIG_FILENAME})")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Create a new dsh-memgraph v2 config file.")
    p_init.add_argument("--raw-dir", default="./dsh_memory")
    p_init.add_argument("--data-dir", default="./.dsh_memgraph")
    p_init.add_argument("--watch-root", action="append", default=[])
    p_init.add_argument("--out", default=DEFAULT_CONFIG_FILENAME)

    p_sync = sub.add_parser("sync", help="Run incremental L1 sync and L2A delta graph update.")
    p_sync.add_argument("--force", action="store_true")
    p_sync.add_argument("--session-id", default=None)

    p_cons = sub.add_parser("consolidate", help="Run L2C offline consolidation (entity merge, communities, decay).")
    p_cons.add_argument("--session-id", default=None)

    p_watch = sub.add_parser("watch", help="Run real-time directory watcher + periodic memory sync.")
    p_watch.add_argument("--sync-interval", type=float, default=15.0)

    p_serve = sub.add_parser("serve", help="Run local HTTP daemon sharing live watcher & graph across dsh sessions.")
    p_serve.add_argument("--host", default=None)
    p_serve.add_argument("--port", type=int, default=None)
    p_serve.add_argument("--no-watch", action="store_true")

    p_query = sub.add_parser("query", help="Query via L4 Arbitration & RRF Multi-Arm Retrieval.")
    p_query.add_argument("query")
    p_query.add_argument("--session-id", default=None)
    p_query.add_argument("--cwd", default=None)
    p_query.add_argument("--project", default=None)
    p_query.add_argument("--as-of", default=None)
    p_query.add_argument("--include-invalidated", action="store_true")
    p_query.add_argument("--hydrate", action="store_true")
    p_query.add_argument("--strategy", choices=["local", "global", "hybrid_escalate"], default=None)
    p_query.add_argument("--top-k", type=int, default=8)
    p_query.add_argument("--json", action="store_true", dest="as_json")

    p_detail = sub.add_parser("detail", help="Follow provenance pointers back to dsh raw memory.")
    p_detail.add_argument("event_id")
    p_detail.add_argument("--context-lines", type=int, default=3)

    p_days = sub.add_parser("days", help="List summarized days and events.")
    p_days.add_argument("--day", default=None)

    sub.add_parser("stats", help="Display bi-temporal graph and index stats.")

    p_export = sub.add_parser("export-graph", help="Export relation graph as Mermaid flowchart.")
    p_export.add_argument("--scope", choices=["local", "global"], default=None)
    p_export.add_argument("--project-id", default=None)
    p_export.add_argument("--include-invalidated", action="store_true")
    p_export.add_argument("--max-nodes", type=int, default=40)

    p_exp_bundle = sub.add_parser("export-bundle", help="Export a portable cross-PC memory bundle JSON.")
    p_exp_bundle.add_argument("--out", default=None, help="Output JSON file path (prints JSON to stdout if omitted)")

    p_imp_bundle = sub.add_parser("import-bundle", help="Import and idempotently merge a portable memory bundle JSON.")
    p_imp_bundle.add_argument("path", help="Path to portable bundle JSON file")

    p_audit = sub.add_parser("audit", help="Show physically isolated recall audit log (recent queries).")
    p_audit.add_argument("--limit", type=int, default=20)

    p_mcp = sub.add_parser("mcp", help="Run zero-dependency stdio MCP server (embedded or --daemon-url proxy).")
    p_mcp.add_argument(
        "--daemon-url",
        default=None,
        help="Forward MCP tool calls to a shared LocalHTTPDaemon (e.g. http://127.0.0.1:18765) for multi-session safety.",
    )
    p_mcp.add_argument(
        "--session-id",
        default=None,
        help="Default DSH session_id attached to MCP calls (falls back to DSH_SESSION_ID env var).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "init":
        cfg = MemGraphConfig(
            raw_memory_dir=args.raw_dir,
            plugin_data_dir=args.data_dir,
            directory=DirectoryConfig(watch_roots=args.watch_root or [str(Path.cwd())]),
        )
        cfg.validate_isolation()
        saved = cfg.save(args.out)
        print(f"Created config at {saved.resolve()}")
        return 0

    if args.command == "mcp":
        daemon_url = args.daemon_url or os.environ.get("DSH_MEMGRAPH_DAEMON_URL")
        session_id = args.session_id or os.environ.get("DSH_SESSION_ID")
        if daemon_url:
            StdioMCPServer(daemon_url=daemon_url, default_session_id=session_id).serve_forever()
            return 0

    cfg_path: str | None = args.config
    if not cfg_path and Path(DEFAULT_CONFIG_FILENAME).exists():
        cfg_path = DEFAULT_CONFIG_FILENAME
    cfg = _load_config(cfg_path)
    with DshMemGraphPlugin(cfg, config_path=cfg_path) as plugin:
        if args.command == "sync":
            print(json.dumps(plugin.sync(force=args.force, session_id=args.session_id), ensure_ascii=False, indent=2))
            return 0

        if args.command == "consolidate":
            print(json.dumps(plugin.consolidate(session_id=args.session_id).to_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "watch":
            plugin.sync()
            backend = plugin.start_watching()
            print(f"Watching {cfg.directory.watch_roots} via backend={backend}. Press Ctrl+C to stop.")
            try:
                while True:
                    time.sleep(args.sync_interval)
                    plugin.container.summarization.sync()
            except KeyboardInterrupt:
                print("Stopping watcher...")
            return 0

        if args.command == "serve":
            import threading

            daemon = LocalHTTPDaemon(plugin, host=args.host, port=args.port)
            daemon.start(background=True)
            print(f"Serving dsh-memgraph HTTP daemon on http://{daemon.host}:{daemon.port}")

            def _initial_boot() -> None:
                try:
                    plugin.sync()
                except Exception:
                    pass
                if not args.no_watch:
                    try:
                        backend = plugin.start_watching()
                        print(f"Live directory watcher started (backend={backend})")
                    except Exception:
                        pass

            threading.Thread(target=_initial_boot, name="dsh-memgraph-boot-sync", daemon=True).start()
            try:
                while True:
                    time.sleep(1.0)
            except KeyboardInterrupt:
                daemon.stop()
            return 0

        if args.command == "query":
            res = plugin.query(
                query=args.query,
                session_id=args.session_id,
                cwd=args.cwd,
                active_project=args.project,
                as_of=args.as_of,
                include_invalidated=args.include_invalidated,
                hydrate=args.hydrate,
                top_k=args.top_k,
                force_strategy=args.strategy,
            )
            if args.as_json:
                print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
                return 0
            dec = res.decision
            print(
                f"[Arbitration] strategy={dec.strategy.value} stage={dec.stage} "
                f"confidence={dec.confidence:.2f} escalated={dec.escalated_to_global} arms={dec.arms_used}"
            )
            for reason in dec.reasons:
                print(f"  - {reason}")
            print(f"\nHits ({len(res.hits)}):")
            for i, hit in enumerate(res.hits, start=1):
                print(
                    f"{i}. [{hit.node_type}|{hit.scope_used}|rrf={hit.score:.4f}|ranks={hit.arm_ranks}] "
                    f"{hit.title} ({hit.node_id})"
                )
                print(f"   {hit.summary}")
                for p in hit.provenance:
                    loc = f"{p.source_path}"
                    if p.start_line is not None:
                        loc += f":L{p.start_line}-L{p.end_line or p.start_line}"
                    print(f"   -> 详细记忆: {loc}")
            return 0

        if args.command == "detail":
            print(json.dumps(plugin.fetch_event_detail(args.event_id, context_lines=args.context_lines), ensure_ascii=False, indent=2))
            return 0

        if args.command == "days":
            if args.day:
                ds = plugin.get_day(args.day)
                print(json.dumps(ds.to_dict() if ds else {"found": False}, ensure_ascii=False, indent=2))
            else:
                for ds in plugin.list_days():
                    print(f"{ds.day} [{ds.status.value}] | events={len(ds.events)} | records={ds.record_count} | {ds.overview}")
            return 0

        if args.command == "stats":
            print(json.dumps(plugin.get_stats(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "export-graph":
            print(
                plugin.export_mermaid(
                    scope=args.scope,
                    project_id=args.project_id,
                    only_valid=not args.include_invalidated,
                    max_nodes=args.max_nodes,
                )
            )
            return 0

        if args.command == "export-bundle":
            print(json.dumps(plugin.export_portable_bundle(output_path=args.out), ensure_ascii=False, indent=2))
            return 0

        if args.command == "import-bundle":
            print(json.dumps(plugin.import_portable_bundle(args.path), ensure_ascii=False, indent=2))
            return 0

        if args.command == "audit":
            print(json.dumps(plugin.list_recall_audit(limit=args.limit), ensure_ascii=False, indent=2))
            return 0

        if args.command == "mcp":
            session_id = args.session_id or os.environ.get("DSH_SESSION_ID")
            StdioMCPServer(plugin, default_session_id=session_id).serve_forever()
            return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
