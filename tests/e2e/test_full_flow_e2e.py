"""End-to-End Verification: Upload -> Live SSE Trace -> HITL Pause -> Controller Approve -> Audit Log + UI."""
from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest

from packages.db.config import get_settings


def _db_available() -> bool:
    try:
        with psycopg.connect(get_settings().database_sync_url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM vendors LIMIT 1")
                return cur.fetchone() is not None
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _db_available(), reason="Seeded ParadeDB not running")


def _wait_http(url: str, proc: subprocess.Popen | None = None, timeout_s: float = 25.0) -> None:
    deadline = time.time() + timeout_s
    with httpx.Client(trust_env=False, timeout=2.0) as client:
        while time.time() < deadline:
            if proc is not None and proc.poll() is not None:
                stderr = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
                raise RuntimeError(f"Server exited early ({proc.returncode}): {stderr}")
            try:
                r = client.get(url)
                if r.status_code == 200:
                    return
            except Exception:
                pass
            time.sleep(0.4)
    raise TimeoutError(f"Service did not become ready at {url}")


def test_e2e_upload_sse_hitl_resume_and_ui_routes():
    api_port = 18081
    web_port = 13081
    api_base = f"http://127.0.0.1:{api_port}"
    web_base = f"http://127.0.0.1:{web_port}"

    import os

    env_vars = {**os.environ, "APP_ENV": "test"}
    api_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "apps.api.main:app", "--host", "127.0.0.1", "--port", str(api_port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env_vars,
    )

    web_proc = None
    next_build_dir = Path("apps/web/.next")
    if next_build_dir.exists():
        web_proc = subprocess.Popen(
            ["cmd", "/c", "npm", "run", "start", "--", "-p", str(web_port)],
            cwd="apps/web",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    created_inv_id = None
    try:
        _wait_http(f"{api_base}/health", proc=api_proc, timeout_s=25.0)

        with httpx.Client(trust_env=False, timeout=30.0) as client:
            # 1. Login as analyst & controller
            r_ana = client.post(
                f"{api_base}/api/v1/auth/login",
                json={"email": "analyst@acme.com", "role": "analyst", "tenant_id": "tenant-acme-corp"},
            )
            assert r_ana.status_code == 200, f"Login failed {r_ana.status_code}: {r_ana.text}"
            analyst_tok = r_ana.json()["access_token"]
            r_ctrl = client.post(
                f"{api_base}/api/v1/auth/login",
                json={"email": "controller@acme.com", "role": "controller", "tenant_id": "tenant-acme-corp"},
            )
            assert r_ctrl.status_code == 200, f"Login failed {r_ctrl.status_code}: {r_ctrl.text}"
            controller_tok = r_ctrl.json()["access_token"]

            # 2. Upload variance invoice (> $250)
            gt = json.loads(Path("evals/corpus/ground_truth.json").read_text(encoding="utf-8"))
            var_pkt = next(
                p for p in gt["packets"]
                if p["scenario"] == "unapproved_freight_surcharge" and abs(float(p["ground_truth"]["expected_variance_usd"])) > 300
            )
            pdf_bytes = Path(var_pkt["pdf_rel_path"]).read_bytes() + f"\n%e2e-{uuid.uuid4().hex[:8]}\n".encode("ascii")

            up_resp = client.post(
                f"{api_base}/api/v1/invoices/upload?run_inline=true",
                headers={"Authorization": f"Bearer {analyst_tok}"},
                files={"file": ("e2e_variance.pdf", pdf_bytes, "application/pdf")},
            )
            assert up_resp.status_code == 200
            up_data = up_resp.json()
            created_inv_id = up_data["invoice_id"]
            thread_id = up_data["thread_id"]
            assert up_data["status"] == "awaiting_approval"

            # 3. Verify SSE stream emits checkpoint + terminal events
            sse_events: list[str] = []
            with client.stream(
                "GET",
                f"{api_base}/api/v1/runs/{thread_id}/stream",
                headers={"Authorization": f"Bearer {controller_tok}"},
            ) as sse_resp:
                assert sse_resp.status_code == 200
                for line in sse_resp.iter_lines():
                    if line:
                        sse_events.append(line)
                    if "terminal" in line:
                        break
            assert any("checkpoint" in ln for ln in sse_events)

            # 4. Controller resumes via Command(resume=...)
            res_resp = client.post(
                f"{api_base}/api/v1/runs/{thread_id}/resume",
                headers={"Authorization": f"Bearer {controller_tok}"},
                json={"status": "approved", "note": "E2E verified against MSA freight clause"},
            )
            assert res_resp.status_code == 200
            assert res_resp.json()["status"] == "completed"

            # 5. Verify staged ledger, audit log, and PDF retrieval
            detail = client.get(
                f"{api_base}/api/v1/invoices/{created_inv_id}",
                headers={"Authorization": f"Bearer {controller_tok}"},
            ).json()
            assert len(detail["staged_entries"]) == 1
            assert any(a["event_type"] == "LEDGER_COMMIT_APPROVED" for a in detail["audit_events"])

            pdf_dl = client.get(
                f"{api_base}/api/v1/invoices/{created_inv_id}/pdf",
                headers={"Authorization": f"Bearer {controller_tok}"},
            )
            assert pdf_dl.status_code == 200
            assert pdf_dl.content.startswith(b"%PDF-")

            # 6. Verify Next.js Control Tower UI routes if built
            if web_proc is not None:
                _wait_http(web_base, proc=web_proc, timeout_s=20.0)
                for route in ("/", "/tower", "/tower/observability", f"/tower/invoices/{created_inv_id}", f"/tower/trace/{thread_id}"):
                    r = client.get(f"{web_base}{route}")
                    assert r.status_code == 200, f"Route {route} returned {r.status_code}"
    finally:
        api_proc.terminate()
        api_proc.wait(timeout=10)
        if web_proc is not None:
            web_proc.terminate()
            web_proc.wait(timeout=10)
        if created_inv_id:
            with psycopg.connect(get_settings().database_sync_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM invoices WHERE id::text = %s", (created_inv_id,))
                conn.commit()
