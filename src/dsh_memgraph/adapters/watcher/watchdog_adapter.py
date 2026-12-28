"""L3: Native OS FSWatcherPort adapter using optional `watchdog` with automatic polling fallback."""

from __future__ import annotations

from pathlib import Path

from dsh_memgraph.adapters.watcher.polling_adapter import PollingWatcherAdapter
from dsh_memgraph.domain.events import DirectoryChangeKind, DirectoryDeltaItem
from dsh_memgraph.domain.ports import FSWatcherPort, IgnoreNamePredicate, RawFSChangeCallback


def _resolve_path(path: str) -> str:
    return str(Path(path).expanduser().resolve())


class WatchdogWatcherAdapter(FSWatcherPort):
    """Uses native watchdog OS events if installed, transparently delegating to PollingWatcherAdapter otherwise."""

    def __init__(
        self,
        ignore_patterns: list[str],
        max_depth: int = 8,
        poll_interval_seconds: float = 1.0,
        prefer_watchdog: bool = True,
    ) -> None:
        self.prefer_watchdog = prefer_watchdog
        self._fallback = PollingWatcherAdapter(
            ignore_patterns=ignore_patterns,
            max_depth=max_depth,
            poll_interval_seconds=poll_interval_seconds,
        )
        self._observer: object | None = None
        self._using_fallback = False

    def start(
        self,
        watch_roots: list[str],
        on_event: RawFSChangeCallback,
        should_ignore: IgnoreNamePredicate | None = None,
    ) -> str:
        if self.prefer_watchdog and self._try_start_watchdog(watch_roots, on_event):
            self._using_fallback = False
            return "watchdog"
        self._using_fallback = True
        return self._fallback.start(watch_roots, on_event, should_ignore=should_ignore)

    def stop(self) -> None:
        if self._observer is not None:
            try:
                self._observer.stop()  # type: ignore[attr-defined]
                self._observer.join(timeout=3.0)  # type: ignore[attr-defined]
            except Exception:
                pass
            self._observer = None
        if self._using_fallback:
            self._fallback.stop()

    def _try_start_watchdog(self, watch_roots: list[str], on_event: RawFSChangeCallback) -> bool:
        try:
            from watchdog.events import FileSystemEventHandler  # type: ignore[import-not-found]
            from watchdog.observers import Observer  # type: ignore[import-not-found]
        except ImportError:
            return False

        class _Handler(FileSystemEventHandler):
            def __init__(self, root_str: str) -> None:
                self.root_str = root_str

            def on_created(self, event: object) -> None:
                if getattr(event, "is_directory", False):
                    on_event(
                        DirectoryDeltaItem(
                            kind=DirectoryChangeKind.CREATED,
                            path=_resolve_path(getattr(event, "src_path")),
                            root_path=self.root_str,
                        )
                    )

            def on_deleted(self, event: object) -> None:
                if getattr(event, "is_directory", False):
                    on_event(
                        DirectoryDeltaItem(
                            kind=DirectoryChangeKind.DELETED,
                            path=_resolve_path(getattr(event, "src_path")),
                            root_path=self.root_str,
                        )
                    )

            def on_moved(self, event: object) -> None:
                if getattr(event, "is_directory", False):
                    on_event(
                        DirectoryDeltaItem(
                            kind=DirectoryChangeKind.MOVED,
                            path=_resolve_path(getattr(event, "src_path")),
                            dest_path=_resolve_path(getattr(event, "dest_path")),
                            root_path=self.root_str,
                        )
                    )

        observer = Observer()
        scheduled = False
        for raw_root in watch_roots:
            root = Path(raw_root).expanduser().resolve()
            if root.exists() and root.is_dir():
                observer.schedule(_Handler(str(root)), str(root), recursive=True)
                scheduled = True
        if not scheduled:
            return False
        observer.start()
        self._observer = observer
        return True
