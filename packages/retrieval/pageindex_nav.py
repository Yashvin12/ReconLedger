"""Vectorless PageIndex-style hierarchical JSONB contract tree navigator."""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

import psycopg
import pymupdf
from psycopg.rows import dict_row

from packages.db.config import get_settings

_SECTION_HDR = re.compile(r"^Section\s+(\d+\.\d+):\s+(.+?)(?:\s*\(Pages\s+\d+-\d+\))?$", re.I)

_DOMAIN_SYNONYMS: dict[str, set[str]] = {
    "freight": {"fuel", "surcharge", "shipping", "liftgate", "waiver", "delivery", "waived", "mobilization", "travel", "callout"},
    "rebate": {"volume", "discount", "tier", "quarterly", "spend", "bulk", "credit", "4900-rebate-credit"},
    "tax": {"exemption", "exempt", "certificate", "resale", "sales", "vat", "municipal", "0.00%"},
    "fx": {"currency", "eur", "usd", "ecb", "exchange", "rate", "lock", "cross-border"},
    "damaged": {"damage", "damaged", "allowance", "shortage", "short-shipped", "grn", "deduction", "credit"},
    "expired": {"expiration", "validity", "window", "90", "days", "expired", "stale"},
    "duplicate": {"double-billed", "resubmission", "duplicate", "unique", "audit"},
    "price": {"pricing", "tolerance", "drift", "lock", "exhibit", "uplift", "cap"},
    "terms": {"payment", "net", "scope", "ordering", "precedence", "match", "3-way"},
}


def build_pageindex_tree_from_pdf(pdf_path: str | Path, doc_id: str, vendor_code: str) -> dict[str, Any]:
    """Structural PDF parser creating a hierarchical PageIndex JSONB tree without shredding tables."""
    doc = pymupdf.open(str(pdf_path))
    nodes: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for page_num, page in enumerate(doc, start=1):
        lines = [ln.strip() for ln in page.get_text("text").splitlines() if ln.strip()]
        for ln in lines:
            m = _SECTION_HDR.match(ln)
            if m:
                if current is not None:
                    nodes.append(current)
                sec_id = m.group(1)
                title = m.group(2).split("(Pages")[0].strip()
                current = {
                    "section_id": sec_id,
                    "title": title,
                    "page_start": page_num,
                    "page_end": page_num,
                    "has_tables": False,
                    "summary": "",
                    "full_text": ln,
                }
            elif current is not None:
                current["page_end"] = page_num
                current["full_text"] += "\n" + ln
                if "|" in ln or "Tier" in ln or "%" in ln:
                    current["has_tables"] = True

    if current is not None:
        nodes.append(current)
    total_pages = len(doc)
    doc.close()

    for n in nodes:
        n["summary"] = n["full_text"][:220].replace("\n", " ")

    return {
        "doc_id": doc_id,
        "vendor_code": vendor_code,
        "total_pages": total_pages,
        "nodes": nodes,
    }


def _expand_tokens(text: str) -> set[str]:
    base = set(re.findall(r"[a-z0-9.\-%]+", text.lower()))
    expanded = set(base)
    for tok in base:
        for k, syns in _DOMAIN_SYNONYMS.items():
            if tok == k or tok in syns:
                expanded.add(k)
                expanded.update(syns)
    return expanded


def score_tree_node(query: str, node: dict[str, Any], exception_codes: list[str] | None = None) -> float:
    """Score a PageIndex JSONB tree node by title, summary, table indicator, and accounting intent."""
    q_tokens = _expand_tokens(query)
    if exception_codes:
        for code in exception_codes:
            q_tokens.update(_expand_tokens(code.replace("_", " ")))

    title_tokens = _expand_tokens(node.get("title", ""))
    summary_tokens = _expand_tokens(node.get("summary", ""))

    title_overlap = len(q_tokens & title_tokens)
    summary_overlap = len(q_tokens & summary_tokens)
    sec_id = str(node.get("section_id", ""))
    exact_sec_bonus = 5.0 if sec_id and sec_id in query else 0.0
    table_bonus = 0.6 if node.get("has_tables") and any(
        w in q_tokens for w in ("rebate", "tier", "tax", "freight", "surcharge", "fx", "rate", "discount")
    ) else 0.0

    return round(title_overlap * 2.2 + summary_overlap * 1.1 + exact_sec_bonus + table_bonus, 4)


def navigate_msa_tree(
    tenant_id: str,
    query: str,
    *,
    vendor_code: str | None = None,
    exception_codes: list[str] | None = None,
    top_k: int = 3,
    conn: psycopg.Connection[Any] | None = None,
) -> dict[str, Any]:
    """Traverse PageIndex JSONB MSA trees and pull intact full sections with page citations."""
    t0 = time.perf_counter()
    settings = get_settings()
    owns_conn = conn is None
    if conn is None:
        conn = psycopg.connect(settings.database_sync_url, row_factory=dict_row)

    try:
        with conn.cursor(row_factory=dict_row) as cur:
            if vendor_code:
                cur.execute(
                    """
                    SELECT doc_id, vendor_code, title, tree_json
                    FROM msa_trees
                    WHERE tenant_id = %s AND vendor_code = %s
                    """,
                    (tenant_id, vendor_code),
                )
            else:
                cur.execute(
                    """
                    SELECT doc_id, vendor_code, title, tree_json
                    FROM msa_trees
                    WHERE tenant_id = %s
                    """,
                    (tenant_id,),
                )
            trees = cur.fetchall()

            candidates: list[tuple[float, str, str, dict[str, Any]]] = []
            for tree in trees:
                tree_json = tree["tree_json"]
                for node in tree_json.get("nodes", []):
                    sc = score_tree_node(query, node, exception_codes=exception_codes)
                    if vendor_code and tree["vendor_code"] == vendor_code:
                        sc += 0.5
                    candidates.append((sc, tree["doc_id"], tree["vendor_code"], node))

            candidates.sort(key=lambda x: x[0], reverse=True)
            selected = candidates[:top_k]

            results: list[dict[str, Any]] = []
            for sc, doc_id, v_code, node in selected:
                cur.execute(
                    """
                    SELECT doc_id, section_id, title, page_start, page_end, has_tables, summary, full_text
                    FROM msa_sections
                    WHERE tenant_id = %s AND doc_id = %s AND section_id = %s
                    LIMIT 1
                    """,
                    (tenant_id, doc_id, node["section_id"]),
                )
                sec = cur.fetchone()
                if sec:
                    results.append({
                        "lane": "pageindex",
                        "doc_id": sec["doc_id"],
                        "vendor_code": v_code,
                        "section_id": sec["section_id"],
                        "title": sec["title"],
                        "page_start": sec["page_start"],
                        "page_end": sec["page_end"],
                        "has_tables": sec["has_tables"],
                        "score": sc,
                        "content": sec["full_text"],
                        "citation": f"{sec['doc_id']} §{sec['section_id']} (pp. {sec['page_start']}-{sec['page_end']})",
                    })

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {"lane": "pageindex", "latency_ms": latency_ms, "results": results}
    finally:
        if owns_conn:
            conn.close()
