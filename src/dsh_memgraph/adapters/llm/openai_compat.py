"""L3: Zero-dependency OpenAI-compatible LLMPort and EmbeddingPort implementations."""

from __future__ import annotations

import hashlib
import json
import math
import re
import urllib.request
from collections import defaultdict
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
        max_tok = 3072 if layer == "L1A_summarization" else 1536
        body = json.dumps(
            {
                "model": self.config.resolved_model(),
                "temperature": self.config.temperature,
                "max_tokens": max_tok,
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


_LOCAL_EN_RE = re.compile(r"[a-z0-9_]+")
_LOCAL_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")

# Bilingual engineering concept buckets enabling cross-lingual paraphrase recall (0 external dependencies)
_BILINGUAL_CONCEPTS: tuple[tuple[str, set[str]], ...] = (
    ("mem", {"内存", "memory", "ram", "oom", "分页池", "nonpaged", "泄漏", "leak", "explorer"}),
    ("cache", {"缓存", "cache", "redis", "valkey", "lru", "ttl", "雪崩"}),
    ("linker", {"链接脚本", "链接", "linker", "ld", "mcu", "单片机", "soc", "flash", "bss", "stm32"}),
    ("sandbox", {"权限", "acl", "sandbox", "沙箱", "icacls", "403", "denied"}),
    ("prompt", {"提示词", "prompt", "system", "embodiment", "embody", "token"}),
    ("ime", {"输入法", "ime", "shift", "imehint", "中英文", "中英", "快捷键", "热键"}),
    ("timeout", {"超时", "timeout", "latency", "延迟", "阻塞", "连接池", "pool"}),
    ("plugin", {"插件", "plugin", "extension", "cordis", "skill", "preset"}),
    ("ratelimit", {"限流", "ratelimit", "令牌桶", "网关", "gateway", "nginx"}),
    ("database", {"数据库", "database", "sqlite", "fts5", "db", "sql", "schema"}),
    ("network", {"tls", "ssl", "curl", "http", "ssh", "proxy", "外网", "端口", "port", "回环"}),
    ("compress", {"zstd", "压缩", "解压", "多帧", "jsonl", "轨迹"}),
    ("dma", {"dma", "缓冲区", "buffer", "环形", "溢出"}),
)


class LocalHashingEmbeddingAdapter(EmbeddingPort):
    """Zero-dependency 256-dim signed Feature Hashing + Bilingual Concept Vectorizer."""

    def __init__(self, dims: int = 256) -> None:
        self.dims = dims

    def is_available(self) -> bool:
        return True

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._encode_one(t or "") for t in texts]

    def _encode_one(self, text: str) -> list[float]:
        low = text.lower()
        features: dict[str, float] = defaultdict(float)

        en_words = _LOCAL_EN_RE.findall(low)
        for w in en_words:
            if len(w) < 2:
                continue
            features[f"w:{w}"] += 1.0
            if len(w) >= 5:
                for i in range(len(w) - 2):
                    features[f"g:{w[i:i+3]}"] += 0.35

        for run in _LOCAL_CJK_RE.findall(low):
            if len(run) <= 2:
                features[f"c:{run}"] += 1.0
            else:
                for i in range(len(run) - 1):
                    features[f"c:{run[i:i+2]}"] += 1.0

        # Bilingual semantic concept bridge (spread across 3 buckets for stable cross-lingual cosine)
        en_set = set(en_words)
        concept_weights: dict[str, float] = {}
        for concept, cues in _BILINGUAL_CONCEPTS:
            hits = 0
            for cue in cues:
                if cue.isascii():
                    if cue in en_set or (len(cue) >= 4 and cue in low):
                        hits += 1
                else:
                    if cue in low:
                        hits += 1
            if hits > 0:
                cw = 2.4 + min(1.2, 0.4 * (hits - 1))
                for slot in range(3):
                    concept_weights[f"__concept__:{concept}:{slot}"] = cw

        vec = [0.0] * self.dims
        for feat, raw_w in features.items():
            weight = (1.0 + math.log(raw_w)) if raw_w > 1.0 else raw_w
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=4).digest()
            idx = int.from_bytes(digest[:2], "little") % self.dims
            sign = 1.0 if (digest[2] & 1) == 0 else -1.0
            vec[idx] += sign * weight
        for feat, cw in concept_weights.items():
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=4).digest()
            idx = int.from_bytes(digest[:2], "little") % self.dims
            sign = 1.0 if (digest[2] & 1) == 0 else -1.0
            vec[idx] += sign * cw

        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0.0:
            inv = 1.0 / norm
            vec = [round(v * inv, 6) for v in vec]
        return vec
