"""Approval-token gated staging ledger commit MCP server (SOX Maker-Checker)."""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

import psycopg
from mcp.server.mcpserver import MCPServer
from psycopg.rows import dict_row

from packages.db.config import get_settings
from packages.mcp_servers.recon_math_mcp import AUTO_CLEAN_TOLERANCE_USD, r2, to_decimal
from packages.security.approval_tokens import ApprovalTokenError, verify_approval_token

mcp = MCPServer("ledger_commit_mcp")


def _compute_audit_hash(prev_hash: str, tenant_id: str, thread_id: str, event_type: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(
        {
            "prev_hash": prev_hash,
            "tenant_id": tenant_id,
            "thread_id": thread_id,
            "event_type": event_type,
            "payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def append_audit_event_sync(
    conn: psycopg.Connection[Any],
    *,
    tenant_id: str,
    thread_id: str,
    invoice_id: str | None,
    event_type: str,
    actor_id: str,
    actor_role: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Append an immutable hash-chained audit event inside the current DB transaction."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT event_hash
            FROM audit_events
            WHERE tenant_id = %s AND thread_id = %s
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            (tenant_id, thread_id),
        )
        row = cur.fetchone()
        prev_hash = row["event_hash"] if row else "GENESIS"
        event_hash = _compute_audit_hash(prev_hash, tenant_id, thread_id, event_type, payload)
        event_id = str(uuid.uuid4())
        cur.execute(
            """
            INSERT INTO audit_events (
                id, tenant_id, thread_id, invoice_id, event_type,
                actor_id, actor_role, payload, prev_hash, event_hash
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
            RETURNING id, event_type, prev_hash, event_hash, created_at
            """,
            (
                event_id,
                tenant_id,
                thread_id,
                invoice_id,
                event_type,
                actor_id,
                actor_role,
                json.dumps(payload),
                prev_hash,
                event_hash,
            ),
        )
        inserted = cur.fetchone()
        return {
            "audit_event_id": str(inserted["id"]),
            "event_type": inserted["event_type"],
            "prev_hash": inserted["prev_hash"],
            "event_hash": inserted["event_hash"],
        }


@mcp.tool()
def commit_staged_ledger_entry(
    tenant_id: str,
    thread_id: str,
    invoice_id: str,
    invoice_hash: str,
    entry_type: str,
    gl_account_code: str,
    amount_usd: str,
    approval_token: str,
    notes: str = "",
) -> dict[str, Any]:
    """Commit a staged ERP ledger entry ONLY after verifying controller approval_token."""
    verified = verify_approval_token(
        approval_token,
        expected_thread_id=thread_id,
        expected_invoice_hash=invoice_hash,
    )
    amount = r2(to_decimal(amount_usd, "amount_usd"))
    if entry_type not in ("gl_posting", "variance_adjustment", "vendor_dispute"):
        raise ValueError(f"Unsupported entry_type: {entry_type}")

    settings = get_settings()
    entry_id = str(uuid.uuid4())
    new_invoice_status = "disputed" if entry_type == "vendor_dispute" else "approved_staged"

    with psycopg.connect(settings.database_sync_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO staged_ledger_entries (
                    id, tenant_id, invoice_id, thread_id, entry_type,
                    gl_account_code, amount_usd, approval_token_jti, approved_by, notes
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    entry_id,
                    tenant_id,
                    invoice_id,
                    thread_id,
                    entry_type,
                    gl_account_code,
                    amount,
                    verified.jti,
                    verified.actor_id,
                    notes,
                ),
            )
            cur.execute(
                """
                UPDATE invoices SET status = %s, updated_at = NOW()
                WHERE id = %s AND tenant_id = %s
                """,
                (new_invoice_status, invoice_id, tenant_id),
            )
        audit = append_audit_event_sync(
            conn,
            tenant_id=tenant_id,
            thread_id=thread_id,
            invoice_id=invoice_id,
            event_type="LEDGER_COMMIT_APPROVED",
            actor_id=verified.actor_id,
            actor_role=verified.actor_role,
            payload={
                "entry_id": entry_id,
                "entry_type": entry_type,
                "gl_account_code": gl_account_code,
                "amount_usd": str(amount),
                "approval_token_jti": verified.jti,
                "notes": notes,
            },
        )
        conn.commit()

    return {
        "committed": True,
        "staged_entry_id": entry_id,
        "invoice_status": new_invoice_status,
        "approved_by": verified.actor_id,
        "approval_token_jti": verified.jti,
        "audit_event": audit,
    }


@mcp.tool()
def auto_stage_clean_match(
    tenant_id: str,
    thread_id: str,
    invoice_id: str,
    gl_account_code: str,
    amount_usd: str,
    abs_variance_usd: str,
    injection_flags: list[str] | None = None,
) -> dict[str, Any]:
    """Auto-stage ONLY clean matches within <= $25.00 tolerance and zero security flags."""
    if injection_flags:
        raise ApprovalTokenError("Cannot auto-stage an invoice with prompt-injection flags.")
    abs_var = r2(to_decimal(abs_variance_usd, "abs_variance_usd"))
    if abs_var > AUTO_CLEAN_TOLERANCE_USD:
        raise ApprovalTokenError(
            f"Variance {abs_var} USD exceeds auto-clean tolerance {AUTO_CLEAN_TOLERANCE_USD} USD; controller approval_token required."
        )

    amount = r2(to_decimal(amount_usd, "amount_usd"))
    settings = get_settings()
    entry_id = str(uuid.uuid4())

    with psycopg.connect(settings.database_sync_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO staged_ledger_entries (
                    id, tenant_id, invoice_id, thread_id, entry_type,
                    gl_account_code, amount_usd, approval_token_jti, approved_by, notes
                )
                VALUES (%s, %s, %s, %s, 'gl_posting', %s, %s, NULL, 'system:auto_clean', 'Within <= $25.00 SOX auto-tolerance')
                """,
                (entry_id, tenant_id, invoice_id, thread_id, gl_account_code, amount),
            )
            cur.execute(
                """
                UPDATE invoices SET status = 'matched', updated_at = NOW()
                WHERE id = %s AND tenant_id = %s
                """,
                (invoice_id, tenant_id),
            )
        audit = append_audit_event_sync(
            conn,
            tenant_id=tenant_id,
            thread_id=thread_id,
            invoice_id=invoice_id,
            event_type="LEDGER_AUTO_STAGED_CLEAN",
            actor_id="system:auto_clean",
            actor_role="system",
            payload={
                "entry_id": entry_id,
                "gl_account_code": gl_account_code,
                "amount_usd": str(amount),
                "abs_variance_usd": str(abs_var),
            },
        )
        conn.commit()

    return {
        "committed": True,
        "staged_entry_id": entry_id,
        "invoice_status": "matched",
        "audit_event": audit,
    }


if __name__ == "__main__":
    mcp.run()
