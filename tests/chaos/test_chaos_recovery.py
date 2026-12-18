"""Chaos engineering tests: worker crash recovery via PostgresSaver & LLM 429 fault resilience."""
from __future__ import annotations

import json
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from langgraph.checkpoint.postgres import PostgresSaver

from packages.agents.recon_graph import (
    build_recon_workflow,
    get_checkpoint_history,
    setup_checkpointer_tables,
)
from packages.db.config import get_settings
from packages.telemetry.llm_gateway import LiteLLMGateway

TENANT_ID = "tenant-acme-corp"


def _db_available() -> bool:
    try:
        with psycopg.connect(get_settings().database_sync_url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM vendors LIMIT 1")
                return cur.fetchone() is not None
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _db_available(), reason="Seeded ParadeDB not running")


def test_crash_mid_graph_resumes_from_exact_postgres_checkpoint():
    """Spawn a real worker subprocess, hard-kill it mid-graph after erp_lookup, and prove exact resume."""
    settings = get_settings()
    setup_checkpointer_tables()

    gt = json.loads(Path("evals/corpus/ground_truth.json").read_text(encoding="utf-8"))
    clean_pkt = next(p for p in gt["packets"] if p["scenario"] == "clean_match")

    inv_id = str(uuid.uuid4())
    thread_id = f"recon-chaos-{inv_id[:8]}"

    with psycopg.connect(settings.database_sync_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO invoices (id, tenant_id, invoice_number, idempotency_key, pdf_path, status, thread_id)
                VALUES (%s, %s, %s, %s, %s, 'ingested', %s)
                """,
                (inv_id, TENANT_ID, f"CHAOS-{inv_id[:6]}", f"chaos-{inv_id}", clean_pkt["pdf_rel_path"], thread_id),
            )
            cur.execute(
                """
                INSERT INTO reconciliation_runs (id, tenant_id, thread_id, invoice_id, status)
                VALUES (%s, %s, %s, %s, 'running')
                """,
                (str(uuid.uuid4()), TENANT_ID, thread_id, inv_id),
            )
        conn.commit()

    # Subprocess script that runs graph and kills itself immediately after 'erp_lookup' superstep
    crash_script = f"""
import os
import packages.agents.recon_graph as rg
from langgraph.checkpoint.postgres import PostgresSaver

orig_math = rg.node_deterministic_math
def crash_before_math(state):
    os._exit(137)  # Simulate SIGKILL / OOM mid-graph right after erp_lookup checkpoint!

rg.node_deterministic_math = crash_before_math
wf = rg.build_recon_workflow()
with PostgresSaver.from_conn_string({settings.database_sync_url!r}) as cp:
    graph = wf.compile(checkpointer=cp)
    graph.invoke({{
        "tenant_id": {TENANT_ID!r},
        "thread_id": {thread_id!r},
        "invoice_id": {inv_id!r},
        "invoice_hash": "chaos-hash",
        "pdf_path": {clean_pkt['pdf_rel_path']!r},
        "idempotency_key": f"chaos-{inv_id}",
        "evidence_items": [],
        "trace_events": [],
        "retrieval_attempts": 0,
        "token_budget_used": 0,
        "cost_usd": 0.0,
        "status": "running",
    }}, config={{"configurable": {{"thread_id": {thread_id!r}}}}}, durability="sync")
"""
    try:
        proc = subprocess.run([sys.executable, "-c", crash_script], capture_output=True, text=True, timeout=30)
        assert proc.returncode == 137, f"Expected simulated SIGKILL exit 137, got {proc.returncode}: {proc.stderr}"

        # Inspect checkpoints persisted before crash
        pre_resume_history = get_checkpoint_history(thread_id)
        assert len(pre_resume_history) >= 2
        latest_before = pre_resume_history[0]
        assert "deterministic_math" in latest_before["next"], f"Expected next=['deterministic_math'], got {latest_before['next']}"

        # Resume in a fresh process/graph invocation with input=None (must NOT re-run sanitize_extract or erp_lookup!)
        wf = build_recon_workflow()
        with PostgresSaver.from_conn_string(settings.database_sync_url) as cp:
            graph = wf.compile(checkpointer=cp)
            resumed_state = graph.invoke(None, config={"configurable": {"thread_id": thread_id}}, durability="sync")

        assert resumed_state["status"] == "completed"
        # Prove sanitize_extract and erp_lookup each executed EXACTLY ONCE across the crash boundary!
        nodes_executed = [ev["node"] for ev in resumed_state["trace_events"]]
        assert nodes_executed.count("sanitize_extract") == 1
        assert nodes_executed.count("erp_lookup") == 1
        assert nodes_executed.count("deterministic_math") == 1
        assert nodes_executed.count("auto_stage_clean") == 1
    finally:
        with psycopg.connect(settings.database_sync_url) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM invoices WHERE id = %s", (inv_id,))
            conn.commit()


@pytest.mark.asyncio
async def test_litellm_gateway_recovers_from_simulated_429_fault(monkeypatch):
    """Verify transient provider 429 errors fall back cleanly without unhandled exceptions."""
    gw = LiteLLMGateway()
    monkeypatch.setattr(gw, "_has_live_credentials", lambda model: True)

    async def always_429(*args, **kwargs):
        raise RuntimeError("HTTP 429 Too Many Requests from upstream provider")

    monkeypatch.setattr(gw, "_call_provider", always_429)

    resp = await gw.complete(
        tier="slm",
        system_prompt="System",
        user_prompt="Check variance",
        deterministic_fallback_fn=lambda: '{"status":"recovered_from_429"}',
    )
    assert '"recovered_from_429"' in resp.content
    assert resp.model == "local-deterministic/slm"
