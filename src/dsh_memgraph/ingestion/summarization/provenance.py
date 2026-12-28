"""L1A: Provenance pointer construction and strict validation guard."""

from __future__ import annotations

from collections import defaultdict

from dsh_memgraph.domain.exceptions import ProvenanceError
from dsh_memgraph.domain.models import MemoryEvent, ProvenancePointer, RawMemoryRecord


def build_provenance_pointers(records: list[RawMemoryRecord]) -> list[ProvenancePointer]:
    """Group source records by file so every derived event links back to exact raw coordinates."""
    by_source: dict[str, list[RawMemoryRecord]] = defaultdict(list)
    for rec in records:
        by_source[rec.source_path].append(rec)

    pointers: list[ProvenancePointer] = []
    for source_path, group in sorted(by_source.items()):
        starts = [r.start_line for r in group if r.start_line is not None]
        ends = [r.end_line for r in group if r.end_line is not None]
        timestamps = sorted(r.timestamp for r in group if r.timestamp)
        sessions = [r.session_id for r in group if r.session_id]
        excerpt = group[0].content.replace("\n", " ").strip()[:160]
        pointers.append(
            ProvenancePointer(
                source_path=source_path,
                start_line=min(starts) if starts else None,
                end_line=max(ends) if ends else None,
                record_ids=tuple(r.record_id for r in group),
                session_id=sessions[0] if sessions else None,
                time_start=timestamps[0] if timestamps else None,
                time_end=timestamps[-1] if timestamps else None,
                excerpt=excerpt,
            )
        )
    return pointers


def ensure_provenance(event: MemoryEvent) -> None:
    """Enforce the L1A invariant: no MemoryEvent may be persisted without valid provenance."""
    if not event.provenance:
        raise ProvenanceError(
            f"MemoryEvent '{event.event_id}' ({event.title}) rejected: missing provenance pointers."
        )
