"""L4 Recall Arm C: Optional dense semantic vector recall arm (degrades cleanly when unconfigured)."""

from __future__ import annotations

from dsh_memgraph.domain.ports import EmbeddingPort, SearchHit, SearchIndexPort


class SemanticVectorArm:
    def __init__(
        self,
        search_index: SearchIndexPort,
        embedding_port: EmbeddingPort | None = None,
    ) -> None:
        self.search_index = search_index
        self.embedding_port = embedding_port

    def is_ready(self) -> bool:
        return (
            self.embedding_port is not None
            and self.embedding_port.is_available()
            and self.search_index.has_vectors()
        )

    def recall(
        self,
        query: str,
        top_k: int = 20,
        project_id: str | None = None,
        days: list[str] | None = None,
    ) -> list[SearchHit]:
        if not self.is_ready() or self.embedding_port is None:
            return []
        try:
            vectors = self.embedding_port.embed([query])
            if not vectors:
                return []
            return self.search_index.search_vector(
                query_embedding=vectors[0],
                top_k=top_k,
                project_id=project_id,
                days=days,
            )
        except Exception:
            return []
