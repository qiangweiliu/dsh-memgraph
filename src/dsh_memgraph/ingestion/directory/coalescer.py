"""L1B: Debounce & coalescing buffer preventing FS event storms (e.g. git checkout / npm install)."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from dsh_memgraph.domain.events import DirectoryChangeKind, DirectoryDeltaItem


CoalescedFlushCallback = Callable[[list[DirectoryDeltaItem]], None]


class DirectoryEventCoalescer:
    """Buffers rapid raw FS events over a sliding window and emits a deduplicated batch."""

    def __init__(self, debounce_ms: int, on_flush: CoalescedFlushCallback) -> None:
        self.debounce_seconds = max(0.02, debounce_ms / 1000.0)
        self._on_flush = on_flush
        self._lock = threading.Lock()
        self._buffer: list[DirectoryDeltaItem] = []
        self._timer: threading.Timer | None = None

    def submit(self, item: DirectoryDeltaItem) -> None:
        with self._lock:
            self._buffer.append(item)
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self.debounce_seconds, self.flush_now)
            self._timer.daemon = True
            self._timer.start()

    def flush_now(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            if not self._buffer:
                return
            raw_items = self._buffer
            self._buffer = []

        coalesced = self.coalesce(raw_items)
        if coalesced:
            self._on_flush(coalesced)

    def stop(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._buffer.clear()

    @staticmethod
    def coalesce(items: list[DirectoryDeltaItem]) -> list[DirectoryDeltaItem]:
        """Deduplicate rapid bursts and pair same-parent DELETE+CREATE into MOVED."""
        result: list[DirectoryDeltaItem] = []
        created_by_path: dict[str, DirectoryDeltaItem] = {}
        deleted_by_path: dict[str, DirectoryDeltaItem] = {}
        passthrough: list[DirectoryDeltaItem] = []

        for item in items:
            if item.kind == DirectoryChangeKind.MOVED:
                passthrough.append(item)
            elif item.kind == DirectoryChangeKind.CREATED:
                if item.path in deleted_by_path:
                    deleted_by_path.pop(item.path)
                    passthrough.append(
                        DirectoryDeltaItem(
                            kind=DirectoryChangeKind.MODIFIED,
                            path=item.path,
                            root_path=item.root_path,
                        )
                    )
                else:
                    created_by_path[item.path] = item
            elif item.kind == DirectoryChangeKind.DELETED:
                if item.path in created_by_path:
                    # Created and deleted within the same debounce window -> cancel out
                    created_by_path.pop(item.path)
                else:
                    deleted_by_path[item.path] = item
            else:
                passthrough.append(item)

        # Pair single DELETE + single CREATE under the same parent directory as MOVED
        matched_del: set[str] = set()
        matched_cre: set[str] = set()
        for del_path, del_item in list(deleted_by_path.items()):
            del_parent = str(Path(del_path).parent)
            candidates = [
                cre_path
                for cre_path in created_by_path
                if cre_path not in matched_cre
                and created_by_path[cre_path].root_path == del_item.root_path
                and str(Path(cre_path).parent) == del_parent
            ]
            if len(candidates) == 1:
                dest = candidates[0]
                matched_del.add(del_path)
                matched_cre.add(dest)
                result.append(
                    DirectoryDeltaItem(
                        kind=DirectoryChangeKind.MOVED,
                        path=del_path,
                        dest_path=dest,
                        root_path=del_item.root_path,
                    )
                )

        for p, item in deleted_by_path.items():
            if p not in matched_del:
                result.append(item)
        for p, item in created_by_path.items():
            if p not in matched_cre:
                result.append(item)
        result.extend(passthrough)
        return result
