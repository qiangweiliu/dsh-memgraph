"""L1A: SummarizationService — strictly separates read-only dsh memory from derived summaries."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Callable

from dsh_memgraph.domain.cancellation import NEVER_CANCELLED, CancellationToken
from dsh_memgraph.domain.config import SummarizationConfig
from dsh_memgraph.domain.events import SummarizationDelta
from dsh_memgraph.domain.models import DayStatus, DaySummary, RawMemoryRecord, WatermarkRecord
from dsh_memgraph.domain.ports import DayExtractorPort, LLMPort, RawMemoryPort, SummaryStorePort
from dsh_memgraph.ingestion.summarization.exporter import export_day_markdown
from dsh_memgraph.ingestion.summarization.extractors import (
    HeuristicExtractor,
    LLMExtractor,
)
from dsh_memgraph.ingestion.summarization.provenance import ensure_provenance


SummarizationDeltaPublisher = Callable[[SummarizationDelta], None]


class SummarizationService:
    """L1A Write Channel: ingests read-only raw memory by watermark and emits SummarizationDelta.

    Strict Boundary:
    - Depends ONLY on L0 domain contracts and SummarizationConfig (never touches global MemGraphConfig).
    - Never writes to raw_memory_dir.
    - Never scans OS workspace directories.
    - Never mutates the knowledge graph directly (emits SummarizationDelta to L2A instead).
    """

    def __init__(
        self,
        config: SummarizationConfig,
        raw_memory: RawMemoryPort,
        summary_store: SummaryStorePort,
        daily_export_dir: Path | None = None,
        llm: LLMPort | None = None,
        extractor: DayExtractorPort | None = None,
        on_delta: SummarizationDeltaPublisher | None = None,
    ) -> None:
        self.config = config
        self.daily_export_dir = daily_export_dir
        self.raw_memory = raw_memory
        self.summary_store = summary_store
        self._on_delta = on_delta
        if extractor is not None:
            self.extractor: DayExtractorPort = extractor
        elif llm is not None and llm.is_available():
            self.extractor = LLMExtractor(llm, config)
        else:
            self.extractor = HeuristicExtractor(config)

    def sync(
        self,
        force: bool = False,
        *,
        cancel_token: CancellationToken | None = None,
    ) -> SummarizationDelta:
        """Incrementally ingest changed raw memory files, apply graph delta, then commit watermarks.

        Interruption Safety (Commit-After-Apply):
        - Cooperative cancellation before/between source reads and day extractions aborts immediately
          without advancing ingestion watermarks (saving LLM calls and guaranteeing automatic recovery).
        - Watermarks are committed ONLY AFTER `on_delta` (L2A graph + L3 FTS5 index) succeeds, so an
          interruption or crash at any stage never leaves watermarks ahead of the knowledge graph.
        """
        token = cancel_token or NEVER_CANCELLED
        token.raise_if_cancelled("s_sum_sync", policy="watermark_preserved")
        sources = self.raw_memory.list_sources()
        changed_sources: list[Path] = []
        file_stats: dict[Path, tuple[float, int, str]] = {}

        for src in sources:
            token.raise_if_cancelled("s_sum_sync", policy="watermark_preserved")
            stat = src.stat()
            digest = self._file_sha1(src)
            file_stats[src] = (stat.st_mtime, stat.st_size, digest)
            wm = self.summary_store.get_watermark(str(src))
            if (
                force
                or wm is None
                or wm.content_hash != digest
                or wm.file_size != stat.st_size
            ):
                changed_sources.append(src)

        if not changed_sources:
            return SummarizationDelta(
                updated_days=[],
                sources_scanned=len(sources),
                sources_changed=0,
            )

        affected_days: set[str] = set()
        records_by_source: dict[Path, list[RawMemoryRecord]] = {}
        for src in changed_sources:
            token.raise_if_cancelled("s_sum_sync", policy="watermark_preserved")
            recs = self.raw_memory.read_records(src)
            records_by_source[src] = recs
            for r in recs:
                affected_days.add(r.day)

        records_by_day: dict[str, list[RawMemoryRecord]] = defaultdict(list)
        for src in sources:
            token.raise_if_cancelled("s_sum_sync", policy="watermark_preserved")
            recs = records_by_source.get(src)
            if recs is None:
                recs = self.raw_memory.read_records(src)
            for r in recs:
                if r.day in affected_days:
                    records_by_day[r.day].append(r)

        today_str = date.today().isoformat()
        updated_days: list[DaySummary] = []

        for day in sorted(affected_days):
            token.raise_if_cancelled(
                "s_sum_sync",
                policy="watermark_preserved",
                partial_result={"days_extracted": [d.day for d in updated_days]},
            )
            day_records = sorted(
                records_by_day[day],
                key=lambda r: (r.timestamp, r.source_path, r.start_line or 0),
            )
            summary = self.extractor.extract_day(day, day_records)
            for ev in summary.events:
                ensure_provenance(ev)
            summary.status = DayStatus.FINALIZED if day < today_str else DayStatus.ACTIVE
            with token.shield():
                self.summary_store.save_day_summary(summary)
                if self.config.export_daily_markdown and self.daily_export_dir is not None:
                    export_day_markdown(self.daily_export_dir, summary)
            updated_days.append(summary)

        token.raise_if_cancelled(
            "s_sum_sync",
            policy="watermark_preserved",
            partial_result={"days_extracted": [d.day for d in updated_days]},
        )

        delta = SummarizationDelta(
            updated_days=updated_days,
            sources_scanned=len(sources),
            sources_changed=len(changed_sources),
            cancel_token=cancel_token,
        )
        # Apply downstream L2A graph + L3 FTS5 updates BEFORE advancing watermarks
        if self._on_delta is not None and delta.updated_days:
            self._on_delta(delta)

        # Only commit watermarks after graph & index delta succeeded cleanly
        with token.shield():
            for src in changed_sources:
                mtime, size, digest = file_stats[src]
                recs = records_by_source.get(src, [])
                last_line = max((r.end_line or 0 for r in recs), default=0)
                self.summary_store.upsert_watermark(
                    WatermarkRecord(
                        source_path=str(src),
                        file_mtime=mtime,
                        file_size=size,
                        last_line=last_line,
                        content_hash=digest,
                    )
                )
        return delta

    @staticmethod
    def _file_sha1(path: Path) -> str:
        h = hashlib.sha1()
        with path.open("rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
        return h.hexdigest()
