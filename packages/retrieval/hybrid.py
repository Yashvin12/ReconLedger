"""Anthropic Contextual Retrieval: ParadeDB pg_search BM25 + pgvector HNSW + RRF + Reranker."""
from __future__ import annotations

import re
import time
from typing import Any

import psycopg
from psycopg.rows import dict_row

from packages.db.config import get_settings
from packages.retrieval.embeddings import embed_text


def _sanitize_bm25_query(query: str) -> str:
    # Keep alphanumeric, spaces, hyphens, dots so Tantivy query parser never throws on punctuation
    tokens = re.findall(r"[A-Za-z0-9._-]+", query)
    return " ".join(tokens[:24]) if tokens else "reconciliation"


def bm25_search(
    conn: psycopg.Connection[Any],
    *,
    tenant_id: str,
    query: str,
    doc_type: str | None = None,
    exclude_doc_type: str | None = None,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Stage-1 ParadeDB pg_search (Tantivy) BM25 retrieval."""
    clean_q = _sanitize_bm25_query(query)
    filters: list[str] = []
    params: list[Any] = [tenant_id]
    if doc_type:
        filters.append("AND doc_type = %s")
        params.append(doc_type)
    if exclude_doc_type:
        filters.append("AND doc_type <> %s")
        params.append(exclude_doc_type)
    sql_filter = " ".join(filters)
    params.extend([clean_q, limit])

    with conn.cursor(row_factory=dict_row) as cur:
        try:
            cur.execute(
                f"""
                SELECT id::text AS id, doc_id, doc_type, section_id, title,
                       context_prefix, raw_text, contextualized_text, metadata_json,
                       paradedb.score(id) AS bm25_score
                FROM knowledge_chunks
                WHERE tenant_id = %s {sql_filter}
                  AND contextualized_text @@@ %s
                ORDER BY bm25_score DESC
                LIMIT %s
                """,
                params,
            )
            rows = cur.fetchall()
        except Exception:
            conn.rollback()
            # Secondary ParadeDB syntax check (`pdb.score`) if extension exposes pdb schema
            cur.execute(
                f"""
                SELECT id::text AS id, doc_id, doc_type, section_id, title,
                       context_prefix, raw_text, contextualized_text, metadata_json,
                       pdb.score(id) AS bm25_score
                FROM knowledge_chunks
                WHERE tenant_id = %s {sql_filter}
                  AND contextualized_text @@@ %s
                ORDER BY bm25_score DESC
                LIMIT %s
                """,
                params,
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def vector_search(
    conn: psycopg.Connection[Any],
    *,
    tenant_id: str,
    query: str,
    doc_type: str | None = None,
    exclude_doc_type: str | None = None,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Stage-1 pgvector HNSW cosine similarity retrieval."""
    vec = embed_text(query)
    vec_literal = "[" + ",".join(f"{x:.6f}" for x in vec) + "]"
    filters: list[str] = []
    params: list[Any] = [vec_literal, tenant_id]
    if doc_type:
        filters.append("AND doc_type = %s")
        params.append(doc_type)
    if exclude_doc_type:
        filters.append("AND doc_type <> %s")
        params.append(exclude_doc_type)
    sql_filter = " ".join(filters)
    params.extend([vec_literal, limit])

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            f"""
            SELECT id::text AS id, doc_id, doc_type, section_id, title,
                   context_prefix, raw_text, contextualized_text, metadata_json,
                   1.0 - (embedding <=> %s::vector) AS vector_score
            FROM knowledge_chunks
            WHERE tenant_id = %s {sql_filter}
            ORDER BY embedding <=> %s::vector ASC
            LIMIT %s
            """,
            params,
        )
        return [dict(r) for r in cur.fetchall()]


def reciprocal_rank_fusion(
    bm25_rows: list[dict[str, Any]],
    vector_rows: list[dict[str, Any]],
    *,
    k: int = 60,
    bm25_weight: float = 1.0,
    vector_weight: float = 1.0,
) -> list[dict[str, Any]]:
    """Fuse BM25 and dense vector rankings via Reciprocal Rank Fusion (RRF)."""
    merged: dict[str, dict[str, Any]] = {}
    scores: dict[str, float] = {}

    for rank, row in enumerate(bm25_rows, start=1):
        rid = str(row["id"])
        merged[rid] = dict(row)
        scores[rid] = scores.get(rid, 0.0) + bm25_weight / (k + rank)

    for rank, row in enumerate(vector_rows, start=1):
        rid = str(row["id"])
        if rid not in merged:
            merged[rid] = dict(row)
        scores[rid] = scores.get(rid, 0.0) + vector_weight / (k + rank)

    ranked = sorted(merged.values(), key=lambda r: scores[str(r["id"])], reverse=True)
    for r in ranked:
        r["rrf_score"] = round(scores[str(r["id"])], 6)
    return ranked


def rerank_candidates(query: str, candidates: list[dict[str, Any]], top_k: int = 5) -> list[dict[str, Any]]:
    """Cross-encoder style precision reranker combining exact financial codes + query coverage + RRF."""
    q_terms = set(re.findall(r"[a-z0-9._-]+", query.lower()))
    exact_codes = {t for t in q_terms if any(ch.isdigit() for ch in t) or "-" in t}

    scored: list[tuple[float, dict[str, Any]]] = []
    for cand in candidates:
        doc_blob = f"{cand.get('title', '')} {cand.get('section_id', '')} {cand.get('contextualized_text', '')}".lower()
        doc_terms = set(re.findall(r"[a-z0-9._-]+", doc_blob))
        overlap = len(q_terms & doc_terms) / max(1, len(q_terms))
        code_hits = sum(1.0 for c in exact_codes if c in doc_blob)
        rrf = float(cand.get("rrf_score", 0.0))
        final_score = round(rrf * 15.0 + overlap * 0.65 + code_hits * 0.35, 4)
        item = dict(cand)
        item["rerank_score"] = final_score
        scored.append((final_score, item))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in scored[:top_k]]


def dense_only_search(
    tenant_id: str,
    query: str,
    *,
    doc_type: str | None = None,
    top_k: int = 5,
    conn: psycopg.Connection[Any] | None = None,
) -> dict[str, Any]:
    """Baseline Dense-Only pgvector RAG (for ablation benchmarking against Hybrid+PageIndex)."""
    t0 = time.perf_counter()
    settings = get_settings()
    owns_conn = conn is None
    if conn is None:
        conn = psycopg.connect(settings.database_sync_url, row_factory=dict_row)
    try:
        rows = vector_search(conn, tenant_id=tenant_id, query=query, doc_type=doc_type, limit=top_k)
        results = [
            {
                "lane": "dense_only",
                "doc_id": r["doc_id"],
                "doc_type": r["doc_type"],
                "section_id": r["section_id"],
                "title": r["title"],
                "score": round(float(r.get("vector_score", 0.0)), 4),
                "content": r["raw_text"],
                "citation": f"{r['doc_id']} §{r['section_id']}",
            }
            for r in rows
        ]
        return {"lane": "dense_only", "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2), "results": results}
    finally:
        if owns_conn:
            conn.close()


def hybrid_contextual_search(
    tenant_id: str,
    query: str,
    *,
    doc_type: str | None = None,
    exclude_doc_type: str | None = None,
    stage1_k: int = 15,
    top_k: int = 5,
    conn: psycopg.Connection[Any] | None = None,
) -> dict[str, Any]:
    """Contextual Hybrid Retrieval: ParadeDB BM25 + pgvector HNSW + RRF + Reranker."""
    t0 = time.perf_counter()
    settings = get_settings()
    owns_conn = conn is None
    if conn is None:
        conn = psycopg.connect(settings.database_sync_url, row_factory=dict_row)
    try:
        bm25_rows = bm25_search(conn, tenant_id=tenant_id, query=query, doc_type=doc_type, exclude_doc_type=exclude_doc_type, limit=stage1_k)
        vec_rows = vector_search(conn, tenant_id=tenant_id, query=query, doc_type=doc_type, exclude_doc_type=exclude_doc_type, limit=stage1_k)
        fused = reciprocal_rank_fusion(bm25_rows, vec_rows, k=60)
        reranked = rerank_candidates(query, fused, top_k=top_k)

        results = [
            {
                "lane": "hybrid",
                "doc_id": r["doc_id"],
                "doc_type": r["doc_type"],
                "section_id": r["section_id"],
                "title": r["title"],
                "score": r["rerank_score"],
                "rrf_score": r.get("rrf_score"),
                "content": r["raw_text"],
                "context_prefix": r["context_prefix"],
                "citation": f"{r['doc_id']} §{r['section_id']}",
            }
            for r in reranked
        ]
        return {"lane": "hybrid", "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2), "results": results}
    finally:
        if owns_conn:
            conn.close()
