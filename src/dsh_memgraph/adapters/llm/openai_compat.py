"""L3: Zero-dependency OpenAI-compatible LLMPort and EmbeddingPort implementations."""

from __future__ import annotations

import json
import re
import urllib.request
from typing import Any, Callable

from dsh_memgraph.domain.config import EmbeddingConfig, LLMConfig
from dsh_memgraph.domain.exceptions import PortAdapterError
from dsh_memgraph.domain.ports import (
    EmbeddingPort,
    LLMPort,
    get_current_llm_layer,
    get_current_llm_session,
)


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def _parse_json_content(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Empty LLM response content")
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    m = _JSON_FENCE_RE.search(text)
    if m:
        parsed = json.loads(m.group(1).strip())
        if isinstance(parsed, dict):
            return parsed
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        parsed = json.loads(text[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"Could not extract JSON object from LLM response: {text[:160]!r}")


class OpenAICompatLLMAdapter(LLMPort):
    def __init__(
        self,
        config: LLMConfig,
        on_usage: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.config = config
        self._on_usage = on_usage

    def is_available(self) -> bool:
        return self.config.is_ready()

    def complete_json(self, system_prompt: str, user_payload: dict[str, Any]) -> dict[str, Any]:
        if not self.is_available():
            raise PortAdapterError("LLM adapter is disabled or missing API key.")
        layer = get_current_llm_layer()
        session_id = get_current_llm_session()
        body = json.dumps(
            {
                "model": self.config.resolved_model(),
                "temperature": self.config.temperature,
                "max_tokens": 2048,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
                ],
            }
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.resolved_api_key()}",
            "X-Memgraph-Layer": layer,
        }
        if session_id:
            headers["X-DSH-Session-Id"] = session_id
        req = urllib.request.Request(
            self.config.resolved_api_base().rstrip("/") + "/chat/completions",
            data=body,
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if self._on_usage is not None and isinstance(data.get("usage"), dict):
                u = data["usage"]
                in_tok = int(u.get("input_tokens", u.get("prompt_tokens", 0)) or 0)
                out_tok = int(u.get("output_tokens", u.get("completion_tokens", 0)) or 0)
                cr_tok = int(u.get("cache_read_tokens", 0) or 0)
                cw_tok = int(u.get("cache_write_tokens", 0) or 0)
                tot_tok = int(u.get("total_tokens", 0) or (in_tok + out_tok + cr_tok + cw_tok))
                try:
                    self._on_usage(
                        {
                            "layer": layer,
                            "session_id": session_id,
                            "model": str(data.get("model") or self.config.resolved_model()),
                            "input_tokens": in_tok,
                            "output_tokens": out_tok,
                            "cache_read_tokens": cr_tok,
                            "cache_write_tokens": cw_tok,
                            "total_tokens": tot_tok,
                        }
                    )
                except Exception:
                    pass
            content = data["choices"][0]["message"]["content"]
            return _parse_json_content(content)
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
