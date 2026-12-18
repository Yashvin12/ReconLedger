"""Read-only ERP & Ledger SQL MCP server (least-privilege erp_readonly DB role)."""
from __future__ import annotations

from typing import Any

import psycopg
from mcp.server.mcpserver import MCPServer
from psycopg.rows import dict_row

from packages.db.config import get_settings

mcp = MCPServer("erp_ledger_mcp")


def _get_readonly_conn() -> psycopg.Connection[dict[str, Any]]:
    settings = get_settings()
    return psycopg.connect(settings.erp_readonly_database_url, row_factory=dict_row)


def _serialize_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out: dict[str, Any] = {}
    for k, v in row.items():
        if hasattr(v, "isoformat"):
            out[k] = v.isoformat()
        elif v is not None and not isinstance(v, (str, int, float, bool, list, dict)):
            out[k] = str(v)
        else:
            out[k] = v
    return out


@mcp.tool()
def lookup_vendor(tenant_id: str, vendor_code: str) -> dict[str, Any] | None:
    """Parameterized read-only lookup of vendor master record."""
    with _get_readonly_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, tenant_id, vendor_code, name, tax_id, currency,
                       payment_terms_days, msa_doc_id, status
                FROM vendors
                WHERE tenant_id = %s AND vendor_code = %s
                LIMIT 1
                """,
                (tenant_id, vendor_code),
            )
            return _serialize_row(cur.fetchone())


@mcp.tool()
def lookup_purchase_order(tenant_id: str, po_number: str) -> dict[str, Any] | None:
    """Parameterized read-only lookup of Purchase Order header and its PO lines."""
    with _get_readonly_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT po.id, po.tenant_id, po.po_number, po.currency, po.status,
                       po.issued_at, po.expires_at, po.total_amount,
                       v.vendor_code, v.name AS vendor_name, v.msa_doc_id
                FROM purchase_orders po
                JOIN vendors v ON v.id = po.vendor_id
                WHERE po.tenant_id = %s AND po.po_number = %s
                LIMIT 1
                """,
                (tenant_id, po_number),
            )
            po = _serialize_row(cur.fetchone())
            if not po:
                return None

            cur.execute(
                """
                SELECT id, line_number, sku, description, quantity, unit_price,
                       gl_account_code, tax_rate
                FROM po_lines
                WHERE tenant_id = %s AND po_id = %s
                ORDER BY line_number ASC
                """,
                (tenant_id, po["id"]),
            )
            po["lines"] = [_serialize_row(r) for r in cur.fetchall()]
            return po


@mcp.tool()
def lookup_goods_receipts(tenant_id: str, po_number: str) -> list[dict[str, Any]]:
    """Parameterized read-only lookup of Goods Receipt Notes (GRNs) for a PO."""
    with _get_readonly_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT gr.id, gr.grn_number, gr.po_line_id, gr.sku,
                       gr.received_qty, gr.damaged_qty, gr.received_at,
                       gr.warehouse_code, gr.notes
                FROM goods_receipts gr
                JOIN purchase_orders po ON po.id = gr.po_id
                WHERE gr.tenant_id = %s AND po.po_number = %s
                ORDER BY gr.received_at ASC
                """,
                (tenant_id, po_number),
            )
            return [_serialize_row(r) for r in cur.fetchall() if r is not None]


@mcp.tool()
def check_duplicate_invoice(
    tenant_id: str,
    vendor_code: str,
    invoice_number: str,
    exclude_invoice_id: str | None = None,
) -> dict[str, Any]:
    """Check if an invoice number already exists for this vendor in the tenant."""
    with _get_readonly_conn() as conn:
        with conn.cursor() as cur:
            if exclude_invoice_id:
                cur.execute(
                    """
                    SELECT id, invoice_number, po_number, status, total_amount, created_at
                    FROM invoices
                    WHERE tenant_id = %s AND vendor_code = %s AND invoice_number = %s
                      AND id::text <> %s
                    LIMIT 1
                    """,
                    (tenant_id, vendor_code, invoice_number, exclude_invoice_id),
                )
            else:
                cur.execute(
                    """
                    SELECT id, invoice_number, po_number, status, total_amount, created_at
                    FROM invoices
                    WHERE tenant_id = %s AND vendor_code = %s AND invoice_number = %s
                    LIMIT 1
                    """,
                    (tenant_id, vendor_code, invoice_number),
                )
            existing = _serialize_row(cur.fetchone())
            return {"is_duplicate": existing is not None, "prior_invoice": existing}


@mcp.tool()
def lookup_gl_account(tenant_id: str, account_code: str) -> dict[str, Any] | None:
    """Lookup GL account metadata and SOX controller override requirements."""
    with _get_readonly_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, account_code, account_name, account_type, department,
                       requires_controller_override
                FROM gl_accounts
                WHERE tenant_id = %s AND account_code = %s
                LIMIT 1
                """,
                (tenant_id, account_code),
            )
            return _serialize_row(cur.fetchone())


if __name__ == "__main__":
    mcp.run()
