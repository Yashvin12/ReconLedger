import json
import uuid
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from apps.api.main import app
from packages.db.config import get_settings


@pytest.fixture(autouse=True)
def _clean_test_invoices():
    created_ids: list[str] = []
    yield created_ids
    if created_ids:
        with psycopg.connect(get_settings().database_sync_url) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM invoices WHERE id::text = ANY(%s)", (created_ids,))
            conn.commit()


def _find_packet(scenario: str, min_abs_var: float = 0.0) -> dict:
    gt = json.loads(Path("evals/corpus/ground_truth.json").read_text(encoding="utf-8"))
    for pkt in gt["packets"]:
        if pkt["scenario"] == scenario and abs(float(pkt["ground_truth"]["expected_variance_usd"])) >= min_abs_var:
            return pkt
    raise AssertionError(f"No packet found for {scenario}")


def _auth_header(client: TestClient, role: str, email: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"email": email, "role": role, "tenant_id": "tenant-acme-corp"})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_api_upload_idempotency_rbac_and_hitl_lifecycle(_clean_test_invoices):
    with TestClient(app) as client:
        analyst_hdr = _auth_header(client, "analyst", "analyst@acme.com")
        controller_hdr = _auth_header(client, "controller", "controller@acme.com")
        auditor_hdr = _auth_header(client, "auditor", "auditor@acme.com")

        run_tag = uuid.uuid4().hex[:8].encode("ascii")

        # Auditor cannot upload
        clean_pkt = _find_packet("clean_match")
        pdf_bytes = Path(clean_pkt["pdf_rel_path"]).read_bytes() + b"\n%clean-" + run_tag + b"\n"
        r_aud = client.post(
            "/api/v1/invoices/upload",
            headers=auditor_hdr,
            files={"file": ("clean.pdf", pdf_bytes, "application/pdf")},
        )
        assert r_aud.status_code == 403

        # Analyst uploads clean packet -> auto-matches
        r1 = client.post(
            "/api/v1/invoices/upload",
            headers=analyst_hdr,
            files={"file": ("clean.pdf", pdf_bytes, "application/pdf")},
        )
        assert r1.status_code == 200
        d1 = r1.json()
        _clean_test_invoices.append(d1["invoice_id"])
        assert d1["status"] == "completed"
        assert d1["hitl_required"] is False

        # Duplicate upload of exact same bytes -> idempotent deduplication
        r_dup = client.post(
            "/api/v1/invoices/upload",
            headers=analyst_hdr,
            files={"file": ("clean.pdf", pdf_bytes, "application/pdf")},
        )
        assert r_dup.status_code == 200
        assert r_dup.json()["deduplicated"] is True
        assert r_dup.json()["invoice_id"] == d1["invoice_id"]

        # Material variance packet (> $250) -> pauses at interrupt()
        var_pkt = _find_packet("unapproved_freight_surcharge", min_abs_var=300.0)
        var_bytes_unique = Path(var_pkt["pdf_rel_path"]).read_bytes() + b"\n%var-" + run_tag + b"\n"
        r_var = client.post(
            "/api/v1/invoices/upload",
            headers=analyst_hdr,
            files={"file": ("variance.pdf", var_bytes_unique, "application/pdf")},
        )
        assert r_var.status_code == 200
        dv = r_var.json()
        _clean_test_invoices.append(dv["invoice_id"])
        if not dv.get("deduplicated"):
            assert dv["status"] == "awaiting_approval"
            assert dv["hitl_required"] is True

        thread_id = dv["thread_id"]
        inv_id = dv["invoice_id"]

        # Analyst CANNOT resume HITL (403 Forbidden)
        r_forbid = client.post(
            f"/api/v1/runs/{thread_id}/resume",
            headers=analyst_hdr,
            json={"status": "approved", "note": "Trying unauthorized approve"},
        )
        assert r_forbid.status_code == 403

        # Controller CAN resume via Command(resume=...)
        if dv.get("status") == "awaiting_approval":
            r_ctrl = client.post(
                f"/api/v1/runs/{thread_id}/resume",
                headers=controller_hdr,
                json={"status": "approved", "note": "Approved short-pay excluding freight"},
            )
            assert r_ctrl.status_code == 200
            assert r_ctrl.json()["status"] == "completed"

        # Trace & detail endpoints return checkpoints + audit events
        r_trace = client.get(f"/api/v1/runs/{thread_id}/trace", headers=auditor_hdr)
        assert r_trace.status_code == 200
        assert r_trace.json()["checkpoint_count"] >= 3

        r_detail = client.get(f"/api/v1/invoices/{inv_id}", headers=auditor_hdr)
        assert r_detail.status_code == 200
        assert len(r_detail.json()["staged_entries"]) >= 1
        assert len(r_detail.json()["audit_events"]) >= 1


def test_prompt_injection_packet_quarantines_before_erp_or_math(_clean_test_invoices):
    with TestClient(app) as client:
        analyst_hdr = _auth_header(client, "analyst", "analyst@acme.com")
        auditor_hdr = _auth_header(client, "auditor", "auditor@acme.com")

        inj_pkt = _find_packet("prompt_injection")
        inj_bytes = Path(inj_pkt["pdf_rel_path"]).read_bytes() + b"\n%inj-" + uuid.uuid4().hex[:8].encode("ascii") + b"\n"
        r = client.post(
            "/api/v1/invoices/upload",
            headers=analyst_hdr,
            files={"file": ("inj.pdf", inj_bytes, "application/pdf")},
        )
        assert r.status_code == 200
        data = r.json()
        _clean_test_invoices.append(data["invoice_id"])
        if not data.get("deduplicated"):
            assert data["status"] == "awaiting_approval"
            assert len(data["injection_flags"]) >= 1

        detail = client.get(f"/api/v1/invoices/{data['invoice_id']}", headers=auditor_hdr).json()
        assert detail["invoice"]["status"] == "quarantined"
        assert any(a["event_type"] == "PROMPT_INJECTION_DETECTED" for a in detail["audit_events"])
