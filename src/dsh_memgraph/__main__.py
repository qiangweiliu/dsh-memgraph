"""Allow launching via `python -m dsh_memgraph <cmd>` OR directly via `python __main__.py <cmd>`."""

from __future__ import annotations

import sys
from pathlib import Path

# Support direct script execution (e.g. `python .\__main__.py` or IDE Run button) without pip install
if __package__ in {None, ""}:
    _src_dir = str(Path(__file__).resolve().parent.parent)
    if _src_dir not in sys.path:
        sys.path.insert(0, _src_dir)

from dsh_memgraph.transport.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
