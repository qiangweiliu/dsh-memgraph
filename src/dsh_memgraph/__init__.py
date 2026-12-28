"""dsh-memgraph v2: Hexagonal + CQRS bi-temporal knowledge-graph global memory plugin for dsh."""

from dsh_memgraph.app.config import (
    ArbitrationConfig,
    ConsolidationConfig,
    DaemonConfig,
    DirectoryConfig,
    EmbeddingConfig,
    LLMConfig,
    MemGraphConfig,
    SummarizationConfig,
)
from dsh_memgraph.app.plugin import DshMemGraphPlugin

__all__ = [
    "ArbitrationConfig",
    "ConsolidationConfig",
    "DaemonConfig",
    "DirectoryConfig",
    "DshMemGraphPlugin",
    "EmbeddingConfig",
    "LLMConfig",
    "MemGraphConfig",
    "SummarizationConfig",
]

__version__ = "0.2.0"
