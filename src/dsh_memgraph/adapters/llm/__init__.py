"""L3: OpenAI-compatible LLMPort & EmbeddingPort adapters using Python stdlib urllib."""

from dsh_memgraph.adapters.llm.openai_compat import (
    OpenAICompatEmbeddingAdapter,
    OpenAICompatLLMAdapter,
)

__all__ = ["OpenAICompatEmbeddingAdapter", "OpenAICompatLLMAdapter"]
