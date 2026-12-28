"""L3: Zero-dependency polling FSWatcherPort adapter with race-free baseline snapshot."""

from __future__ import annotations

import fnmatch
import os
import threading
from pathlib import Path

from dsh_memgraph.domain.events import DirectoryChangeKind, DirectoryDeltaItem
from dsh_memgraph.domain.ports import FSWatcherPort, IgnoreNamePredicate, RawFSChangeCallback


class PollingWatcherAdapter(FSWatcherPort):
    """Lightweight incremental polling watcher used when watchdog is unavailable or disabled."""

    def __init__(
        self,
        ignore_patterns: list[str],
        max_depth: int = 8,
        poll_interval_seconds: float = 1.0,
    ) -> None:
        self.ignore_patterns = ignore_patterns
        self.max_depth = max_depth
        self.poll_interval_seconds = poll_interval_seconds
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(
        self,
        watch_roots: list[str],
        on_event: RawFSChangeCallback,
        should_ignore: IgnoreNamePredicate | None = None,
    ) -> str:
        if self._thread is not None:
            return "polling"
        self._stop_event.clear()
        ignore_fn = should_ignore or self._default_ignore
        baseline = self._snapshot(watch_roots, ignore_fn)
        self._thread = threading.Thread(
            target=self._loop,
            args=(watch_roots, baseline, on_event, ignore_fn),
            name="dsh-memgraph-polling-watcher",
            daemon=True,
        )
        self._thread.start()
        return "polling"

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def _default_ignore(self, name: str) -> bool:
        return any(fnmatch.fnmatch(name, pat.rstrip("/")) for pat in self.ignore_patterns if "/" not in pat)

    def _snapshot(self, watch_roots: list[str], ignore_fn: IgnoreNamePredicate) -> dict[str, set[str]]:
        result: dict[str, set[str]] = {}
        for raw_root in watch_roots:
            root = Path(raw_root).expanduser().resolve()
            if not root.exists() or not root.is_dir():
                continue
            dirs: set[str] = set()
            base_depth = len(root.parts)
            for dirpath, dirnames, _ in os.walk(root):
                cur = Path(dirpath)
                depth = len(cur.parts) - base_depth
                dirnames[:] = [d for d in dirnames if not ignore_fn(d) and depth < self.max_depth]
                dirs.add(str(cur))
            result[str(root)] = dirs
        return result

    def _loop(
        self,
        watch_roots: list[str],
        prev: dict[str, set[str]],
        on_event: RawFSChangeCallback,
        ignore_fn: IgnoreNamePredicate,
    ) -> None:
        while not self._stop_event.wait(self.poll_interval_seconds):
            curr = self._snapshot(watch_roots, ignore_fn)
            for root_str, curr_dirs in curr.items():
                prev_dirs = prev.get(root_str, set())
                for rem in sorted(prev_dirs - curr_dirs):
                    on_event(
                        DirectoryDeltaItem(
                            kind=DirectoryChangeKind.DELETED,
                            path=rem,
                            root_path=root_str,
                        )
                    )
                for add in sorted(curr_dirs - prev_dirs):
                    on_event(
                        DirectoryDeltaItem(
                            kind=DirectoryChangeKind.CREATED,
                            path=add,
                            root_path=root_str,
                        )
                    )
            prev = curr
