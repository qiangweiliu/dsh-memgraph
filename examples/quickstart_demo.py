"""End-to-end demonstration of dsh-memgraph v2 (Hexagonal + CQRS + Bi-Temporal + PPR/FTS5 RRF)."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from dsh_memgraph import DirectoryConfig, DshMemGraphPlugin, MemGraphConfig


def main() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    sample_raw = repo_root / "examples" / "sample_dsh_memory"

    with tempfile.TemporaryDirectory(prefix="dsh_memgraph_v2_demo_") as tmp:
        tmp_path = Path(tmp)
        ws_root = tmp_path / "workspaces"

        (ws_root / "alpha-api" / "src" / "auth").mkdir(parents=True)
        (ws_root / "alpha-api" / "docs").mkdir(parents=True)
        (ws_root / "alpha-api" / "pyproject.toml").write_text('[project]\nname = "alpha-api"\n', encoding="utf-8")

        (ws_root / "beta-billing" / "services").mkdir(parents=True)
        (ws_root / "beta-billing" / "package.json").write_text('{"name": "beta-billing"}\n', encoding="utf-8")

        raw_copy = tmp_path / "dsh_raw_memory"
        shutil.copytree(sample_raw, raw_copy)
        plugin_data = tmp_path / "plugin_derived_data"

        config = MemGraphConfig(
            raw_memory_dir=str(raw_copy),
            plugin_data_dir=str(plugin_data),
            directory=DirectoryConfig(watch_roots=[str(ws_root)]),
        )

        with DshMemGraphPlugin(config) as plugin:
            print("=== 1. Incremental Sync (L1 -> EventBus -> L2A + FTS5) ===")
            print(plugin.sync())

            print("\n=== 2. Bi-Temporal Fact Claims (Redis invalidated by Valkey on 2026-12-27) ===")
            for claim_edge in plugin.list_fact_claims(only_valid=False):
                print(
                    f"  {claim_edge.properties.get('subject')} -[{claim_edge.properties.get('predicate')}]-> "
                    f"{claim_edge.properties.get('object')} | valid_at={claim_edge.valid_at} | invalid_at={claim_edge.invalid_at}"
                )

            print("\n=== 3. Offline Consolidation (L2C: Entity Resolution + Communities + Decay) ===")
            print(plugin.consolidate().to_dict())
            for comm in plugin.list_communities():
                print(f"  Community: {comm.title} -> {comm.summary}")

            print("\n=== 4. Local Query inside alpha-api (PPR + FTS5 RRF) ===")
            local_res = plugin.query(
                "当前项目的 JWT 和 Valkey 改了什么？",
                cwd=str(ws_root / "alpha-api" / "src" / "auth"),
            )
            print("Decision:", local_res.decision.to_dict())
            for hit in local_res.hits[:3]:
                print(f"  Hit: {hit.title} | scope={hit.scope_used} | rrf={hit.score:.4f} | ranks={hit.arm_ranks}")

            print("\n=== 5. Ambiguous Query Triggering Local -> Global Escalation + On-Demand Hydration ===")
            esc_res = plugin.query(
                "离线对账 SQLite WAL 方案是什么？",
                cwd=str(ws_root / "alpha-api"),
                hydrate=True,
            )
            print("Decision:", esc_res.decision.to_dict())
            if esc_res.hits:
                top = esc_res.hits[0]
                print(f"  Top Hit: {top.title} | scope={top.scope_used} | ranks={top.arm_ranks}")
                if top.hydrated_snippets:
                    print("  Hydrated raw snippet:\n", top.hydrated_snippets[0]["raw_content"])

            print("\n=== 6. Mermaid Graph Preview ===")
            print(plugin.export_mermaid(max_nodes=24))


if __name__ == "__main__":
    main()
