import uuid

import psycopg
import pytest

from packages.db.config import get_settings
from packages.mcp_servers.erp_ledger_mcp import (
    lookup_gl_account,
    lookup_goods_receipts,
    lookup_purchase_order,
    lookup_vendor,
)
from packages.mcp_servers.ledger_commit_mcp import (
    auto_stage_clean_match,
    commit_staged_ledger_entry,
)
from packages.security.approval_tokens import (
    ApprovalTokenError,
    compute_invoice_hash,
    issue_approval_token,
)

TENANT_ID = "tenant-acme-corp"


def _db_available() -> bool:
    try:
        with psycopg.connect(get_settings().database_sync_url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM vendors LIMIT 1")
                return cur.fetchone() is not None
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _db_available(), reason="Seeded PostgreSQL not running")


def test_erp_ledger_mcp_readonly_queries_and_write_block():
    vendor = lookup_vendor(TENANT_ID, "VND-ACME")
    assert vendor is not None
    assert vendor["msa_doc_id"] == "MSA-VND-ACME-2026"

    po = lookup_purchase_order(TENANT_ID, "PO-2026-1001")
    assert po is not None
    assert len(po["lines"]) >= 1

    grns = lookup_goods_receipts(TENANT_ID, "PO-2026-1001")
    assert len(grns) >= 1

    gl = lookup_gl_account(TENANT_ID, "6100-FREIGHT")
    assert gl is not None

    # Verify erp_readonly cannot mutate tables
    with psycopg.connect(get_settings().erp_readonly_database_url) as conn:
        with conn.cursor() as cur:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("DELETE FROM vendors WHERE vendor_code = 'VND-ACME'")


def test_ledger_commit_mcp_approval_token_and_immutable_audit_log():
    settings = get_settings()
    inv_id = str(uuid.uuid4())
    thread_id = f"recon-test-{inv_id[:8]}"
    inv_hash = compute_invoice_hash(TENANT_ID, inv_id)

    # Create dummy invoice row for FK
    with psycopg.connect(settings.database_sync_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO invoices (id, tenant_id, invoice_number, vendor_code, po_number, idempotency_key, pdf_path, total_amount)
                VALUES (%s, %s, %s, 'VND-ACME', 'PO-2026-1001', %s, 'evals/corpus/invoices/packet_001_INV-ACME-5001.pdf', 1500.00)
                """,
                (inv_id, TENANT_ID, f"INV-TEST-{inv_id[:6]}", f"idem-{inv_id}"),
            )
        conn.commit()

    try:
        # 1. Reject bad token
        with pytest.raises(ApprovalTokenError):
            commit_staged_ledger_entry(
                tenant_id=TENANT_ID,
                thread_id=thread_id,
                invoice_id=inv_id,
                invoice_hash=inv_hash,
                entry_type="gl_posting",
                gl_account_code="5010-COGS-RAW",
                amount_usd="1500.00",
                approval_token="forged.token",
            )

        # 2. Reject auto-stage when variance > $25 or injection_flags present
        with pytest.raises(ApprovalTokenError):
            auto_stage_clean_match(
                tenant_id=TENANT_ID,
                thread_id=thread_id,
                invoice_id=inv_id,
                gl_account_code="5010-COGS-RAW",
                amount_usd="1500.00",
                abs_variance_usd="300.00",
                injection_flags=[],
            )
        with pytest.raises(ApprovalTokenError):
            auto_stage_clean_match(
                tenant_id=TENANT_ID,
                thread_id=thread_id,
                invoice_id=inv_id,
                gl_account_code="5010-COGS-RAW",
                amount_usd="1500.00",
                abs_variance_usd="0.00",
                injection_flags=["pattern:imperative_ignore"],
            )

        # 3. Valid controller token commits staged entry and writes immutable audit_event
        token = issue_approval_token(
            thread_id=thread_id,
            invoice_hash=inv_hash,
            actor_id="controller-jane",
            actor_role="controller",
        )
        res = commit_staged_ledger_entry(
            tenant_id=TENANT_ID,
            thread_id=thread_id,
            invoice_id=inv_id,
            invoice_hash=inv_hash,
            entry_type="gl_posting",
            gl_account_code="5010-COGS-RAW",
            amount_usd="1500.00",
            approval_token=token,
            notes="Verified against MSA Section 2.1",
        )
        assert res["committed"] is True
        assert res["approved_by"] == "controller-jane"
        audit_id = res["audit_event"]["audit_event_id"]

        # 4. Verify audit_events trigger blocks UPDATE and DELETE
        with psycopg.connect(settings.database_sync_url) as conn:
            with conn.cursor() as cur:
                with pytest.raises(psycopg.errors.RaiseException):
                    cur.execute("UPDATE audit_events SET actor_id = 'attacker' WHERE id = %s", (audit_id,))
                conn.rollback()
                with pytest.raises(psycopg.errors.RaiseException):
                    cur.execute("DELETE FROM audit_events WHERE id = %s", (audit_id,))
                conn.rollback()
    finally:
        # Clean up test invoice (audit_events remains immutable; invoice_id is not FK-constrained on audit_events)
        with psycopg.connect(settings.database_sync_url) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM invoices WHERE id = %s", (inv_id,))
            conn.commit()
