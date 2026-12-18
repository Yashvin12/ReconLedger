"""ARQ async worker for PDF ingestion, PageIndex MSA indexing, and durable LangGraph reconciliation."""
from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import psycopg
from arq.connections import RedisSettings

from packages.agents.recon_graph import ReconGraphState, run_recon_graph, setup_checkpointer_tables
from packages.db.config import get_settings
from packages.retrieval.pageindex_nav import build_pageindex_tree_from_pdf


async def reconcile_invoice_task(
    ctx: dict[str, Any],
    *,
    tenant_id: str,
    invoice_id: str,
    thread_id: str,
    pdf_path: str,
    idempotency_key: str,
    invoice_hash: str,
) -> dict[str, Any]:
    """Execute durable LangGraph reconciliation in background worker and publish trace events."""
    initial_state: ReconGraphState = {
        "tenant_id": tenant_id,
        "thread_id": thread_id,
        "invoice_id": invoice_id,
        "invoice_hash": invoice_hash,
        "pdf_path": pdf_path,
        "idempotency_key": idempotency_key,
        "evidence_items": [],
        "trace_events": [],
        "retrieval_attempts": 0,
        "token_budget_used": 0,
        "cost_usd": 0.0,
        "status": "running",
    }
    result = await asyncio.to_thread(run_recon_graph, initial_state, thread_id=thread_id)

    redis = ctx.get("redis")
    if redis is not None:
        await redis.publish(
            f"recon:stream:{thread_id}",
            json.dumps({
                "event": "run_update",
                "thread_id": thread_id,
                "status": result.get("status", "completed"),
                "trace_events": result.get("trace_events", []),
            }),
        )
    return {
        "thread_id": thread_id,
        "invoice_id": invoice_id,
        "status": result.get("status", "completed"),
    }


async def index_msa_pdf_task(
    ctx: dict[str, Any],
    *,
    tenant_id: str,
    doc_id: str,
    vendor_code: str,
    pdf_path: str,
    title: str,
) -> dict[str, Any]:
    """Parse an uploaded MSA PDF into a PageIndex JSONB tree and store sections in Postgres."""
    tree = await asyncio.to_thread(build_pageindex_tree_from_pdf, pdf_path, doc_id, vendor_code)
    settings = get_settings()
    with psycopg.connect(settings.database_sync_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO msa_trees (id, tenant_id, doc_id, vendor_code, title, effective_date, expiration_date, total_pages, tree_json)
                VALUES (%s, %s, %s, %s, %s, '2026-01-01', '2026-12-31', %s, %s::jsonb)
                ON CONFLICT (tenant_id, doc_id) DO UPDATE
                SET tree_json = EXCLUDED.tree_json, total_pages = EXCLUDED.total_pages
                """,
                (str(uuid.uuid4()), tenant_id, doc_id, vendor_code, title, tree["total_pages"], json.dumps(tree)),
            )
            for node in tree["nodes"]:
                cur.execute(
                    """
                    INSERT INTO msa_sections (id, tenant_id, doc_id, section_id, title, page_start, page_end, has_tables, summary, full_text)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (tenant_id, doc_id, section_id) DO UPDATE
                    SET full_text = EXCLUDED.full_text, summary = EXCLUDED.summary
                    """,
                    (
                        str(uuid.uuid4()),
                        tenant_id,
                        doc_id,
                        node["section_id"],
                        node["title"],
                        node["page_start"],
                        node["page_end"],
                        node["has_tables"],
                        node["summary"],
                        node["full_text"],
                    ),
                )
        conn.commit()
    return {"doc_id": doc_id, "sections": len(tree["nodes"])}


async def startup(ctx: dict[str, Any]) -> None:
    await asyncio.to_thread(setup_checkpointer_tables)


class WorkerSettings:
    functions = [reconcile_invoice_task, index_msa_pdf_task]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 10
    job_timeout = 300
