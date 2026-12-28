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
        full_rebuild_days: set[str] = set()
        records_by_source: dict[Path, list[RawMemoryRecord]] = {}
        delta_records_by_day: dict[str, list[RawMemoryRecord]] = defaultdict(list)

        for src in changed_sources:
            token.raise_if_cancelled("s_sum_sync", policy="watermark_preserved")
            recs = self.raw_memory.read_records(src)
            records_by_source[src] = recs
            wm = self.summary_store.get_watermark(str(src))
            _, size, _ = file_stats[src]
            # Mem0-style incremental delta: if file only appended new lines, extract ONLY new records!
            can_incremental = (
                not force
                and wm is not None
                and wm.last_line > 0
                and size >= wm.file_size
            )
            if can_incremental:
                new_recs = [r for r in recs if (r.end_line or 0) > wm.last_line]
                for r in new_recs:
                    affected_days.add(r.day)
                    delta_records_by_day[r.day].append(r)
            else:
                for r in recs:
                    affected_days.add(r.day)
                    full_rebuild_days.add(r.day)

        records_by_day: dict[str, list[RawMemoryRecord]] = defaultdict(list)
        if full_rebuild_days:
            # Only scan other files for days that truly require a full rebuild
            for src in sources:
                token.raise_if_cancelled("s_sum_sync", policy="watermark_preserved")
                recs = records_by_source.get(src)
                if recs is None:
                    recs = self.raw_memory.read_records(src)
                for r in recs:
                    if r.day in full_rebuild_days:
                        records_by_day[r.day].append(r)

        today_str = date.today().isoformat()
        updated_days: list[DaySummary] = []

        for day in sorted(affected_days):
            token.raise_if_cancelled(
                "s_sum_sync",
                policy="watermark_preserved",
                partial_result={"days_extracted": [d.day for d in updated_days]},
            )
            existing_day = None if day in full_rebuild_days else self.summary_store.get_day_summary(day)
            if existing_day is not None and day not in full_rebuild_days:
                day_records = sorted(
                    delta_records_by_day[day],
                    key=lambda r: (r.timestamp, r.source_path, r.start_line or 0),
                )
            else:
                day_records = sorted(
                    records_by_day[day] or delta_records_by_day[day],
                    key=lambda r: (r.timestamp, r.source_path, r.start_line or 0),
                )
            if not day_records:
                continue
            if hasattr(self.extractor, "set_prior_context"):
                prior_items = self._collect_prior_context(day, include_same_day=existing_day)
                self.extractor.set_prior_context(prior_items)
            extracted = self.extractor.extract_day(day, day_records)
            for ev in extracted.events:
                ensure_provenance(ev)
            if existing_day is not None and day not in full_rebuild_days:
                summary = self._merge_day_summary(existing_day, extracted)
            else:
                summary = extracted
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

    def _collect_prior_context(
        self,
        current_day: str,
        limit: int = 24,
        include_same_day: DaySummary | None = None,
    ) -> list[dict[str, object]]:
        """Gather recent prior events (and existing same-day events during delta merge) for state tracking."""
        items: list[dict[str, object]] = []
        ordered_days: list[DaySummary] = []
        if include_same_day is not None and include_same_day.events:
            ordered_days.append(include_same_day)
        prior_days = [d for d in self.summary_store.list_day_summaries() if d.day < current_day and d.events]
        prior_days.sort(key=lambda d: d.day, reverse=True)
        ordered_days.extend(prior_days)
        for ds in ordered_days:
            for ev in ds.events:
                items.append(
                    {
                        "event_id": ev.event_id,
                        "day": ev.day,
                        "event_kind": ev.event_kind,
                        "title": ev.title,
                        "summary": ev.summary[:220],
                        "decisions": ev.decisions[:3],
                        "related_paths": ev.related_paths[:3],
                        "fact_claims": [c.to_dict() for c in ev.fact_claims[:3]],
                    }
                )
                if len(items) >= limit:
                    return items
        return items

    def _merge_day_summary(self, existing: DaySummary, delta: DaySummary) -> DaySummary:
        """Merge newly extracted delta events into an existing DaySummary (supporting in-place event merge)."""
        by_id = {e.event_id: e for e in existing.events}
        for ev in delta.events:
            prev = by_id.get(ev.event_id)
            if prev is None:
                by_id[ev.event_id] = ev
            else:
                # In-place merge: preserve full provenance, decisions, entities, claims, and updated summary
                merged_summary = prev.summary
                if ev.summary and ev.summary not in prev.summary:
                    merged_summary = f"{prev.summary}；{ev.summary}"[:600]
                merged_decisions = list(dict.fromkeys([*prev.decisions, *ev.decisions]))[:8]
                merged_entities = list(dict.fromkeys([*prev.entities, *ev.entities]))[:16]
                merged_paths = list(dict.fromkeys([*prev.related_paths, *ev.related_paths]))[:12]
                merged_claims = list(prev.fact_claims)
                seen_claims = {(c.subject.lower(), c.predicate.lower(), c.obj.lower()) for c in merged_claims}
                for c in ev.fact_claims:
                    key = (c.subject.lower(), c.predicate.lower(), c.obj.lower())
                    if key not in seen_claims:
                        merged_claims.append(c)
                        seen_claims.add(key)
                merged_prov = list(prev.provenance)
                for p in ev.provenance:
                    if not any(
                        bp.source_path == p.source_path and bp.start_line == p.start_line
                        for bp in merged_prov
                    ):
                        merged_prov.append(p)
                prev.summary = merged_summary
                prev.decisions = merged_decisions
                prev.entities = merged_entities
                prev.related_paths = merged_paths
                prev.fact_claims = merged_claims
                prev.provenance = merged_prov
                prev.source_turns += ev.source_turns
                prev.importance = max(prev.importance, ev.importance)
                if ev.occurred_at > prev.occurred_at:
                    prev.occurred_at = ev.occurred_at
        merged_events = sorted(by_id.values(), key=lambda e: (-e.importance, e.event_id))[: self.config.max_events_per_day]
        merged_sources = sorted(set(existing.source_files) | set(delta.source_files))
        top_titles = [e.title for e in merged_events[:4]]
        overview = (
            f"{existing.day} 共梳理 {len(merged_events)} 件实质事件：" + "；".join(top_titles)
            if merged_events
            else existing.overview
        )
        return DaySummary(
            day=existing.day,
            overview=overview,
            events=merged_events,
            source_files=merged_sources,
            record_count=existing.record_count + delta.record_count,
            status=existing.status,
        )

    @staticmethod
    def _file_sha1(path: Path) -> str:
        h = hashlib.sha1()
        with path.open("rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
        return h.hexdigest()
