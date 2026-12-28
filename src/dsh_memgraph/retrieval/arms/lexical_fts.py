"""L4 Recall Arm B: SQLite FTS5 / BM25 lexical recall arm."""

from __future__ import annotations

from dsh_memgraph.domain.ports import SearchHit, SearchIndexPort


class LexicalFTSArm:
    def __init__(self, search_index: SearchIndexPort) -> None:
        self.search_index = search_index

    def recall(
        self,
        query: str,
        top_k: int = 20,
        project_id: str | None = None,
        days: list[str] | None = None,
    ) -> list[SearchHit]:
        return self.search_index.search_lexical(
            query=query,
            top_k=top_k,
            project_id=project_id,
            days=days,
        )
