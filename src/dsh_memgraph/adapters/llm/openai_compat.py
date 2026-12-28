"""L3: Zero-dependency OpenAI-compatible LLMPort and EmbeddingPort implementations."""

from __future__ import annotations

import json
import urllib.request
from typing import Any

from dsh_memgraph.domain.config import EmbeddingConfig, LLMConfig
from dsh_memgraph.domain.exceptions import PortAdapterError
from dsh_memgraph.domain.ports import EmbeddingPort, LLMPort


class OpenAICompatLLMAdapter(LLMPort):
    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def is_available(self) -> bool:
        return self.config.is_ready()

    def complete_json(self, system_prompt: str, user_payload: dict[str, Any]) -> dict[str, Any]:
        if not self.is_available():
            raise PortAdapterError("LLM adapter is disabled or missing API key.")
        body = json.dumps(
            {
                "model": self.config.model,
                "temperature": self.config.temperature,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
                ],
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            self.config.api_base.rstrip("/") + "/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.resolved_api_key()}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return json.loads(data["choices"][0]["message"]["content"])
        except Exception as exc:
            raise PortAdapterError(f"LLM completion failed: {exc}") from exc


class OpenAICompatEmbeddingAdapter(EmbeddingPort):
    def __init__(self, config: EmbeddingConfig) -> None:
        self.config = config

    def is_available(self) -> bool:
        return self.config.is_ready()

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.is_available():
            raise PortAdapterError("Embedding adapter is disabled or missing API key.")
        if not texts:
            return []
        body = json.dumps({"model": self.config.model, "input": texts}).encode("utf-8")
        req = urllib.request.Request(
            self.config.api_base.rstrip("/") + "/embeddings",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.resolved_api_key()}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            items = sorted(data.get("data", []), key=lambda x: x.get("index", 0))
            return [list(map(float, item["embedding"])) for item in items]
        except Exception as exc:
            raise PortAdapterError(f"Embedding call failed: {exc}") from exc
