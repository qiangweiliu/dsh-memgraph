"""L3: SearchIndexPort adapter backed by SQLite FTS5 (BM25) + local cosine vector table."""

from __future__ import annotations

import array
import json
import math
import re
import sqlite3
from typing import Any

from dsh_memgraph.adapters.storage.sqlite_bundle import SQLiteBundle, utc_now_iso
from dsh_memgraph.domain.ports import SearchHit, SearchIndexPort


EN_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")

# High-frequency Chinese/English filler tokens that waste the 24-token FTS5 query budget
CJK_FILLER_BIGRAMS = {
    "一下", "什么", "怎么", "哪些", "这个", "那个", "当前", "现在", "目前", "之前",
    "可以", "需要", "应该", "没有", "不是", "还是", "或者", "因为", "所以", "如果",
    "已经", "就是", "我们", "你们", "他们", "进行", "通过", "使用", "一个", "这里",
    "那里", "关于", "请问", "帮我", "帮忙", "查看", "看看", "做过", "做了", "月份",
    "聊过", "提到", "说过", "当时", "那条", "消息", "里面", "东西", "方面", "时候",
    "记得", "哪个", "那次", "上周", "本周", "昨天", "今天", "前天", "上月", "本月",
}
EN_FILLER_TOKENS = {
    "the", "and", "for", "with", "that", "this", "from", "have", "what", "which",
    "how", "can", "are", "was", "were", "you", "your", "our", "about", "into",
}


def segment_for_fts(text: str, *, for_query: bool = False) -> list[str]:
    """Produce FTS5-friendly multilingual tokens (prioritizing identifiers & substantive CJK bigrams)."""
    low = text.lower()
    en_tokens: list[str] = []
    cjk_tokens: list[str] = []
    for m in EN_TOKEN_RE.findall(low):
        if len(m) >= 2:
            if not (for_query and m in EN_FILLER_TOKENS):
                en_tokens.append(m)
            if "_" in m:
                for part in m.split("_"):
                    if len(part) >= 2 and not (for_query and part in EN_FILLER_TOKENS):
                        en_tokens.append(part)
    for run in CJK_RUN_RE.findall(low):
        if len(run) <= 2:
            if not (for_query and run in CJK_FILLER_BIGRAMS):
                cjk_tokens.append(run)
        else:
            for i in range(len(run) - 1):
                bg = run[i : i + 2]
                if for_query and bg in CJK_FILLER_BIGRAMS:
                    continue
                cjk_tokens.append(bg)
            if len(run) <= 6 and not (for_query and run in CJK_FILLER_BIGRAMS):
                cjk_tokens.append(run)
    # Prioritize specific ASCII/code identifiers first, then substantive CJK bigrams
    tokens = en_tokens + cjk_tokens
    if for_query and not tokens:
        # Fallback to unfiltered tokens if the entire query consisted of common words
        return segment_for_fts(text, for_query=False)
    return tokens


class SQLiteSearchIndexAdapter(SearchIndexPort):
    """Combines native SQLite FTS5 (BM25) with optional dense cosine vector retrieval."""

    def __init__(self, bundle: SQLiteBundle) -> None:
        self._b = bundle

    def upsert_document(
        self,
        node_id: str,
        node_type: str,
        scope: str,
        project_id: str | None,
        day: str | None,
        title: str,
        body: str,
        embedding: list[float] | None = None,
    ) -> None:
        now = utc_now_iso()
        tokens_text = " ".join(segment_for_fts(f"{title} {body}"))
        with self._b.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO search_docs (node_id, node_type, scope, project_id, day, title, body, tokens_text, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(node_id) DO UPDATE SET
                    node_type = excluded.node_type,
                    scope = excluded.scope,
                    project_id = excluded.project_id,
                    day = excluded.day,
                    title = excluded.title,
                    body = excluded.body,
                    tokens_text = excluded.tokens_text,
                    updated_at = excluded.updated_at
                """,
                (node_id, node_type, scope, project_id, day, title, body, tokens_text, now),
            )
            if self._b.fts5_enabled:
                self._b.conn.execute("DELETE FROM search_fts WHERE node_id = ?", (node_id,))
                self._b.conn.execute(
                    "INSERT INTO search_fts (node_id, tokens_text) VALUES (?, ?)",
                    (node_id, tokens_text),
                )
            if embedding:
                norm = math.sqrt(sum(v * v for v in embedding))
                if norm > 0:
                    blob, scale, dim = self._quantize_int8(embedding)
                    self._b.conn.execute(
                        """
                        INSERT INTO search_vectors (node_id, embedding_json, embedding_blob, quant_scale, dim, norm, updated_at)
                        VALUES (?, '', ?, ?, ?, ?, ?)
                        ON CONFLICT(node_id) DO UPDATE SET
                            embedding_json = excluded.embedding_json,
                            embedding_blob = excluded.embedding_blob,
                            quant_scale = excluded.quant_scale,
                            dim = excluded.dim,
                            norm = excluded.norm,
                            updated_at = excluded.updated_at
                        """,
                        (node_id, blob, scale, dim, norm, now),
                    )

    def delete_document(self, node_id: str) -> None:
        with self._b.write_transaction() as conn:
            conn.execute("DELETE FROM search_docs WHERE node_id = ?", (node_id,))
            if self._b.fts5_enabled:
                conn.execute("DELETE FROM search_fts WHERE node_id = ?", (node_id,))

    def search_lexical(
        self,
        query: str,
        top_k: int = 20,
        project_id: str | None = None,
        days: list[str] | None = None,
    ) -> list[SearchHit]:
        q_tokens = list(dict.fromkeys(segment_for_fts(query, for_query=True)))
        if not q_tokens and not days:
            return []

        fts_hits: list[SearchHit] = []
        if self._b.fts5_enabled and q_tokens:
            try:
                fts_hits = self._search_fts5(q_tokens, top_k=top_k, project_id=project_id, days=days)
            except sqlite3.OperationalError:
                fts_hits = []

        if len(fts_hits) >= min(top_k, 4):
            return fts_hits

        # Supplement sparse FTS5 recall with fuzzy substring & token-overlap scan (partial project names / CJK phrases)
        fallback_hits = self._search_fallback(
            q_tokens,
            top_k=top_k,
            project_id=project_id,
            days=days,
            raw_query=query,
        )
        if not fts_hits:
            return fallback_hits
        seen = {h.node_id for h in fts_hits}
        merged = list(fts_hits)
        for h in fallback_hits:
            if h.node_id not in seen:
                seen.add(h.node_id)
                merged.append(h)
        return merged[:top_k]

    def _search_fts5(
        self,
        q_tokens: list[str],
        top_k: int,
        project_id: str | None,
        days: list[str] | None,
    ) -> list[SearchHit]:
        fts_expr = " OR ".join(f'"{t}"' for t in q_tokens[:24])
        clauses = ["search_fts MATCH ?"]
        params: list[Any] = [fts_expr]
        if project_id is not None:
            clauses.append("d.project_id = ?")
            params.append(project_id)
        if days:
            placeholders = ",".join("?" for _ in days)
            clauses.append(f"d.day IN ({placeholders})")
            params.extend(days)

        sql = f"""
            SELECT d.node_id, -bm25(search_fts) AS raw_score
            FROM search_fts
            JOIN search_docs d ON d.node_id = search_fts.node_id
            WHERE {' AND '.join(clauses)}
            ORDER BY bm25(search_fts) ASC
            LIMIT ?
        """
        params.append(top_k)
        with self._b.lock:
            rows = self._b.conn.execute(sql, params).fetchall()
        # Normalize positive BM25 scores cleanly into (0, 1]
        return [
            SearchHit(
                node_id=r["node_id"],
                score=max(0.01, float(r["raw_score"])),
                channel="fts5",
            )
            for r in rows
        ]

    def _search_fallback(
        self,
        q_tokens: list[str],
        top_k: int,
        project_id: str | None,
        days: list[str] | None,
        raw_query: str = "",
    ) -> list[SearchHit]:
        clauses: list[str] = []
        params: list[Any] = []
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        if days:
            placeholders = ",".join("?" for _ in days)
            clauses.append(f"day IN ({placeholders})")
            params.extend(days)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._b.lock:
            rows = self._b.conn.execute(
                f"SELECT node_id, title, body, tokens_text FROM search_docs {where}",
                params,
            ).fetchall()

        q_set = set(q_tokens)
        # Extract fuzzy substring needles (identifiers >= 3 chars or CJK tokens >= 2 chars)
        needles = [t for t in q_tokens if len(t) >= 2][:12]
        raw_clean = raw_query.strip().lower()
        scored: list[SearchHit] = []
        for r in rows:
            doc_tokens = set(r["tokens_text"].split())
            title_low = str(r["title"] or "").lower()
            body_low = str(r["body"] or "").lower()
            combined_low = f"{title_low} {body_low}"

            overlap = len(q_set & doc_tokens) if q_set else 0
            sub_hits = 0.0
            for needle in needles:
                if needle in title_low:
                    sub_hits += 1.5
                elif needle in body_low:
                    sub_hits += 0.8
            if raw_clean and len(raw_clean) >= 2 and raw_clean in title_low:
                sub_hits += 2.0

            if overlap > 0 or sub_hits > 0:
                denom = max(len(q_set), 1)
                score = (overlap + 0.6 * sub_hits) / denom
                scored.append(SearchHit(node_id=r["node_id"], score=score, channel="fts5"))
            elif days and not q_set:
                scored.append(SearchHit(node_id=r["node_id"], score=0.25, channel="fts5"))
        scored.sort(key=lambda h: (-h.score, h.node_id))
        return scored[:top_k]

    def search_vector(
        self,
        query_embedding: list[float],
        top_k: int = 20,
        project_id: str | None = None,
        days: list[str] | None = None,
    ) -> list[SearchHit]:
        q_norm = math.sqrt(sum(v * v for v in query_embedding))
        if q_norm == 0.0:
            return []

        clauses: list[str] = []
        params: list[Any] = []
        if project_id is not None:
            clauses.append("d.project_id = ?")
            params.append(project_id)
        if days:
            placeholders = ",".join("?" for _ in days)
            clauses.append(f"d.day IN ({placeholders})")
            params.extend(days)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        sql = f"""
            SELECT v.node_id, v.embedding_json, v.embedding_blob, v.quant_scale, v.dim, v.norm
            FROM search_vectors v
            JOIN search_docs d ON d.node_id = v.node_id
            {where}
        """
        with self._b.lock:
            rows = self._b.conn.execute(sql, params).fetchall()

        q_dim = len(query_embedding)
        hits: list[SearchHit] = []
        for r in rows:
            blob = r["embedding_blob"]
            if blob is not None and int(r["dim"] or 0) == q_dim:
                vec = self._dequantize_int8(blob, float(r["quant_scale"] or 1.0))
            elif r["embedding_json"]:
                vec = json.loads(r["embedding_json"])
            else:
                continue
            if len(vec) != q_dim:
                continue
            dot = sum(a * b for a, b in zip(query_embedding, vec))
            denom = q_norm * float(r["norm"])
            if denom > 0:
                sim = dot / denom
                if sim >= 0.18:
                    hits.append(SearchHit(node_id=r["node_id"], score=sim, channel="vector"))
        hits.sort(key=lambda h: (-h.score, h.node_id))
        return hits[:top_k]

    def rerank_late_interaction(
        self,
        query: str,
        candidate_ids: list[str],
    ) -> dict[str, float]:
        """Lightweight ColBERT-inspired token-level MaxSim reranker over candidate docs (pure stdlib)."""
        q_tokens = list(dict.fromkeys(segment_for_fts(query, for_query=True)))[:24]
        if not q_tokens or not candidate_ids:
            return {}
        unique_ids = list(dict.fromkeys(candidate_ids))[:64]
        placeholders = ",".join("?" for _ in unique_ids)
        with self._b.lock:
            rows = self._b.conn.execute(
                f"SELECT node_id, title, tokens_text FROM search_docs WHERE node_id IN ({placeholders})",
                unique_ids,
            ).fetchall()

        scores: dict[str, float] = {}
        for r in rows:
            nid = r["node_id"]
            title_toks = set(segment_for_fts(str(r["title"] or ""), for_query=False))
            doc_toks = set(str(r["tokens_text"] or "").split()) | title_toks
            if not doc_toks:
                scores[nid] = 0.0
                continue
            total_max_sim = 0.0
            for qt in q_tokens:
                if qt in title_toks:
                    total_max_sim += 1.0
                    continue
                if qt in doc_toks:
                    total_max_sim += 0.85
                    continue
                best = 0.0
                q_len = len(qt)
                for dt in doc_toks:
                    if q_len >= 3 and (qt in dt or dt in qt):
                        cand = min(q_len, len(dt)) / max(q_len, len(dt)) * 0.72
                        if cand > best:
                            best = cand
                total_max_sim += best
            scores[nid] = round(min(1.0, total_max_sim / len(q_tokens)), 4)
        return scores

    @staticmethod
    def _quantize_int8(vec: list[float]) -> tuple[bytes, float, int]:
        max_abs = max((abs(v) for v in vec), default=0.0)
        scale = (max_abs / 127.0) if max_abs > 0.0 else 1.0
        inv = 1.0 / scale
        arr = array.array("b", (max(-127, min(127, int(round(v * inv)))) for v in vec))
        return arr.tobytes(), scale, len(vec)

    @staticmethod
    def _dequantize_int8(blob: bytes, scale: float) -> list[float]:
        arr = array.array("b")
        arr.frombytes(blob)
        return [v * scale for v in arr]

    def has_vectors(self) -> bool:
        with self._b.lock:
            cnt = self._b.conn.execute("SELECT COUNT(*) FROM search_vectors").fetchone()[0]
            return cnt > 0
