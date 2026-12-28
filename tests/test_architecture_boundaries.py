"""Automated AST architecture boundary guard preventing cross-layer coupling regressions."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path


SRC_ROOT = Path(__file__).resolve().parent.parent / "src" / "dsh_memgraph"

# Strict import whitelist per layer (only `app/container.py` is allowed as Composition Root).
ALLOWED_CROSS_LAYER_IMPORTS: dict[str, set[str]] = {
    "domain": set(),                  # L0: zero internal layer imports
    "ingestion": {"domain"},          # L1: may ONLY import L0 domain
    "graph": {"domain"},              # L2: may ONLY import L0 domain
    "adapters": {"domain"},           # L3: may ONLY import L0 domain
    "retrieval": {"domain"},          # L4: may ONLY import L0 domain
    "transport": {"domain", "app"},   # L5B: may ONLY import L0 domain + L5A app facade
}

# L0 domain must also remain free of external/IO runtime modules
FORBIDDEN_STDLIB_IN_DOMAIN = {"sqlite3", "urllib", "http", "socket", "subprocess", "watchdog"}


class TestArchitectureBoundaries(unittest.TestCase):
    def test_strict_hexagonal_import_whitelist(self) -> None:
        violations: list[str] = []

        for py_file in sorted(SRC_ROOT.rglob("*.py")):
            rel = py_file.relative_to(SRC_ROOT)
            if len(rel.parts) == 1:
                continue  # top-level __init__.py re-exports
            layer = rel.parts[0]
            tree = ast.parse(py_file.read_text(encoding="utf-8"))

            for node in ast.walk(tree):
                imported_modules: list[str] = []
                if isinstance(node, ast.Import):
                    imported_modules.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported_modules.append(node.module)

                for mod in imported_modules:
                    top_pkg = mod.split(".")[0]
                    if layer == "domain" and top_pkg in FORBIDDEN_STDLIB_IN_DOMAIN:
                        violations.append(f"{rel.as_posix()}:L{node.lineno} forbidden IO/runtime import '{mod}' in L0 domain")

                    if not mod.startswith("dsh_memgraph."):
                        continue
                    target_parts = mod.split(".")
                    target_layer = target_parts[1]
                    if target_layer == layer:
                        # Additionally enforce L1A <-> L1B strict sub-layer isolation
                        if layer == "ingestion" and len(rel.parts) >= 3 and len(target_parts) >= 3:
                            src_sub = rel.parts[1]
                            dst_sub = target_parts[2]
                            if src_sub in {"summarization", "directory"} and dst_sub in {"summarization", "directory"} and src_sub != dst_sub:
                                violations.append(
                                    f"{rel.as_posix()}:L{node.lineno} cross-sublayer import '{mod}' between L1A and L1B"
                                )
                        continue

                    if layer == "app":
                        # Only app/container.py acts as Composition Root; app/plugin.py & others stay decoupled
                        if rel.name != "container.py" and target_layer != "domain":
                            violations.append(
                                f"{rel.as_posix()}:L{node.lineno} non-container app module imports '{mod}'"
                            )
                        continue

                    allowed = ALLOWED_CROSS_LAYER_IMPORTS.get(layer, set())
                    if target_layer not in allowed:
                        violations.append(
                            f"{rel.as_posix()}:L{node.lineno} layer '{layer}' cannot import '{mod}' (allowed: {sorted(allowed)})"
                        )

        self.assertEqual(violations, [], "Architecture boundary violations detected:\n" + "\n".join(violations))


if __name__ == "__main__":
    unittest.main()
