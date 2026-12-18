"""Parameterized SQL + ParadeDB BM25 lane for exact PO, GRN, SKU, and GL lookups."""
from __future__ import annotations

import re
import time
from typing import Any

import psycopg
from psycopg.rows import dict_row

from packages.db.config import get_settings

_PO_RE = re.compile(r"\b(PO-\d{4}-\d+)\b", re.I)
_SKU_RE = re.compile(r"\b(SKU-[A-Z0-9]+)\b", re.I)
_GL_RE = re.compile(r"\b(\d{4}-[A-Z-]+)\b", re.I)


def sql_bm25_lookup(
    tenant_id: str,
    query: str,
    *,
    po_number: str | None = None,
    top_k: int = 5,
    conn: psycopg.Connection[Any] | None = None,
) -> dict[str, Any]:
    """Fast deterministic SQL + po_lines BM25 lookup (<15ms)."""
    t0 = time.perf_counter()
    settings = get_settings()
    owns_conn = conn is None
    if conn is None:
        conn = psycopg.connect(settings.erp_readonly_database_url, row_factory=dict_row)

    results: list[dict[str, Any]] = []
    try:
        target_po = po_number or (m.group(1).upper() if (m := _PO_RE.search(query)) else None)
        skus = [s.upper() for s in _SKU_RE.findall(query)]
        gls = [g.upper() for g in _GL_RE.findall(query)]

        with conn.cursor(row_factory=dict_row) as cur:
            if target_po:
                cur.execute(
                    """
                    SELECT po.po_number, po.status, po.currency, po.total_amount,
                           v.vendor_code, v.msa_doc_id, pl.sku, pl.quantity, pl.unit_price, pl.gl_account_code
                    FROM purchase_orders po
                    JOIN vendors v ON v.id = po.vendor_id
                    JOIN po_lines pl ON pl.po_id = po.id
                    WHERE po.tenant_id = %s AND po.po_number = %s
                    ORDER BY pl.line_number ASC
                    LIMIT %s
                    """,
                    (tenant_id, target_po, top_k),
                )
                for row in cur.fetchall():
                    results.append({
                        "lane": "sql",
                        "doc_id": row["po_number"],
                        "section_id": row["sku"],
                        "title": f"{row['po_number']} ({row['vendor_code']}) {row['sku']}",
                        "score": 1.0,
                        "content": f"PO {row['po_number']} status={row['status']} SKU={row['sku']} qty={row['quantity']} unit_price={row['unit_price']} GL={row['gl_account_code']}",
                        "citation": f"ERP:{row['po_number']}:{row['sku']}",
                    })

            if skus and not target_po:
                cur.execute(
                    """
                    SELECT po.po_number, pl.sku, pl.description, pl.unit_price, pl.gl_account_code
                    FROM po_lines pl
                    JOIN purchase_orders po ON po.id = pl.po_id
                    WHERE pl.tenant_id = %s AND pl.sku = ANY(%s)
                    LIMIT %s
                    """,
                    (tenant_id, skus, top_k),
                )
                for row in cur.fetchall():
                    results.append({
                        "lane": "sql",
                        "doc_id": row["po_number"],
                        "section_id": row["sku"],
                        "title": f"{row['sku']} — {row['description']}",
                        "score": 0.95,
                        "content": f"SKU={row['sku']} unit_price={row['unit_price']} GL={row['gl_account_code']}",
                        "citation": f"ERP:{row['po_number']}:{row['sku']}",
                    })

            if gls:
                cur.execute(
                    """
                    SELECT account_code, account_name, account_type, requires_controller_override
                    FROM gl_accounts
                    WHERE tenant_id = %s AND account_code = ANY(%s)
                    """,
                    (tenant_id, gls),
                )
                for row in cur.fetchall():
                    results.append({
                        "lane": "sql",
                        "doc_id": "GL_CHART",
                        "section_id": row["account_code"],
                        "title": f"{row['account_code']} — {row['account_name']}",
                        "score": 1.0,
                        "content": f"GL {row['account_code']} ({row['account_type']}), controller_override={row['requires_controller_override']}",
                        "citation": f"GL:{row['account_code']}",
                    })

            if not results:
                # BM25 fallback on po_lines
                clean = " ".join(re.findall(r"[A-Za-z0-9._-]+", query)[:12]) or "steel"
                cur.execute(
                    """
                    SELECT pl.sku, pl.description, pl.unit_price, pl.gl_account_code, po.po_number
                    FROM po_lines pl
                    JOIN purchase_orders po ON po.id = pl.po_id
                    WHERE pl.tenant_id = %s AND pl.description @@@ %s
                    LIMIT %s
                    """,
                    (tenant_id, clean, top_k),
                )
                for row in cur.fetchall():
                    results.append({
                        "lane": "sql",
                        "doc_id": row["po_number"],
                        "section_id": row["sku"],
                        "title": f"{row['sku']} — {row['description']}",
                        "score": 0.85,
                        "content": f"SKU={row['sku']} unit_price={row['unit_price']} GL={row['gl_account_code']}",
                        "citation": f"ERP:{row['po_number']}:{row['sku']}",
                    })

        return {"lane": "sql", "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2), "results": results}
    finally:
        if owns_conn:
            conn.close()
