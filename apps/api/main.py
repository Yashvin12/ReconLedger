"""FastAPI Gateway for ReconLedger AI Control Tower."""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import redis.asyncio as aioredis
from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Header,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from psycopg.rows import dict_row
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from packages.agents.recon_graph import (
    ReconGraphState,
    get_checkpoint_history,
    resume_recon_graph,
    run_recon_graph,
    setup_checkpointer_tables,
)
from packages.db.config import get_settings
from packages.security.approval_tokens import compute_invoice_hash, issue_approval_token
from packages.security.auth import (
    AuthenticatedUser,
    AuthError,
    Role,
    assert_role,
    create_access_token,
    decode_access_token,
)
from packages.telemetry.otel import init_telemetry

UPLOAD_DIR = Path("data/uploads")
MAX_PDF_BYTES = 10 * 1024 * 1024  # 10 MB

_RATE_LIMIT_MEM: dict[str, list[float]] = {}


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, uuid.UUID):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_safe(v) for v in obj]
    return obj


@asynccontextmanager
async def lifespan(app: FastAPI):
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    init_telemetry()
    try:
        await asyncio.to_thread(setup_checkpointer_tables)
    except Exception:
        pass
    settings = get_settings()
    try:
        app.state.redis = aioredis.from_url(settings.redis_url, decode_responses=True)
        await app.state.redis.ping()
    except Exception:
        app.state.redis = None
    yield
    if getattr(app.state, "redis", None) is not None:
        await app.state.redis.aclose()


app = FastAPI(
    title="ReconLedger AI Control Tower API",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
FastAPIInstrumentor.instrument_app(app)


# --- Auth & RBAC ---

class LoginRequest(BaseModel):
    email: str = "controller@acme.com"
    role: Role = "controller"
    tenant_id: str = "tenant-acme-corp"


class ResumeRequest(BaseModel):
    status: str = Field(..., pattern="^(approved|rejected|edited_approved)$")
    note: str = ""
    edited_action: dict[str, Any] | None = None


def get_current_user(authorization: str | None = Header(default=None)) -> AuthenticatedUser:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing Bearer JWT token")
    token = authorization.split(" ", 1)[1].strip()
    try:
        return decode_access_token(token)
    except AuthError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc


def require_roles(*allowed: Role):
    def _dep(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
        try:
            assert_role(user, allowed)
        except AuthError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        return user

    return _dep


async def _enforce_rate_limit(tenant_id: str, limit: int = 120, window_s: int = 60) -> None:
    now = time.time()
    r = getattr(app.state, "redis", None)
    if r is not None:
        try:
            key = f"ratelimit:{tenant_id}:{int(now // window_s)}"
            cnt = await r.incr(key)
            if cnt == 1:
                await r.expire(key, window_s)
            if cnt > limit:
                raise HTTPException(status_code=429, detail="Sliding-window rate limit exceeded")
            return
        except HTTPException:
            raise
        except Exception:
            pass
    bucket = [t for t in _RATE_LIMIT_MEM.get(tenant_id, []) if now - t < window_s]
    if len(bucket) >= limit:
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
    bucket.append(now)
    _RATE_LIMIT_MEM[tenant_id] = bucket


# --- Endpoints ---

@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "reconledger-api"}


@app.post("/api/v1/auth/login")
def login(body: LoginRequest) -> dict[str, Any]:
    user_id = f"usr-{body.role}-{hashlib.sha256(body.email.encode()).hexdigest()[:8]}"
    token = create_access_token(
        user_id=user_id,
        email=body.email,
        tenant_id=body.tenant_id,
        role=body.role,
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"user_id": user_id, "email": body.email, "tenant_id": body.tenant_id, "role": body.role},
    }


def _launch_sync_graph(initial_state: ReconGraphState, thread_id: str) -> dict[str, Any]:
    return run_recon_graph(initial_state, thread_id=thread_id)


def _create_and_run_invoice(
    *,
    tenant_id: str,
    pdf_bytes: bytes,
    filename: str,
    pdf_path: Path,
    run_inline: bool,
    background_tasks: BackgroundTasks | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    idem_key = hashlib.sha256(tenant_id.encode("utf-8") + b":" + pdf_bytes).hexdigest()
    inv_hash = compute_invoice_hash(tenant_id, pdf_bytes)

    with psycopg.connect(settings.database_sync_url, row_factory=dict_row) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT id, thread_id, status, invoice_number, variance_usd
                FROM invoices
                WHERE idempotency_key = %s
                LIMIT 1
                """,
                (idem_key,),
            )
            existing = cur.fetchone()
            if existing:
                return {
                    "deduplicated": True,
                    "invoice_id": str(existing["id"]),
                    "thread_id": existing["thread_id"],
                    "status": existing["status"],
                    "idempotency_key": idem_key,
                }

            inv_id = str(uuid.uuid4())
            thread_id = f"recon-{inv_id[:12]}"
            sla_due = datetime.now(UTC) + timedelta(hours=24)

            cur.execute(
                """
                INSERT INTO invoices (id, tenant_id, invoice_number, idempotency_key, pdf_path, status, thread_id)
                VALUES (%s, %s, %s, %s, %s, 'ingested', %s)
                """,
                (inv_id, tenant_id, f"PENDING-{inv_id[:6]}", idem_key, str(pdf_path), thread_id),
            )
            cur.execute(
                """
                INSERT INTO reconciliation_runs (id, tenant_id, thread_id, invoice_id, status, sla_due_at)
                VALUES (%s, %s, %s, %s, 'running', %s)
                """,
                (str(uuid.uuid4()), tenant_id, thread_id, inv_id, sla_due),
            )
        conn.commit()

    initial_state: ReconGraphState = {
        "tenant_id": tenant_id,
        "thread_id": thread_id,
        "invoice_id": inv_id,
        "invoice_hash": inv_hash,
        "pdf_path": str(pdf_path),
        "idempotency_key": idem_key,
        "evidence_items": [],
        "trace_events": [],
        "retrieval_attempts": 0,
        "token_budget_used": 0,
        "cost_usd": 0.0,
        "status": "running",
    }

    if run_inline or background_tasks is None:
        final_state = _launch_sync_graph(initial_state, thread_id)
        is_interrupted = "__interrupt__" in final_state
        effective_status = "awaiting_approval" if is_interrupted else final_state.get("status", "completed")
        effective_hitl = True if is_interrupted else bool(final_state.get("hitl_required", False))
        return {
            "deduplicated": False,
            "invoice_id": inv_id,
            "thread_id": thread_id,
            "invoice_hash": inv_hash,
            "idempotency_key": idem_key,
            "status": effective_status,
            "hitl_required": effective_hitl,
            "injection_flags": final_state.get("injection_flags", []),
        }

    background_tasks.add_task(_launch_sync_graph, initial_state, thread_id)
    return {
        "deduplicated": False,
        "invoice_id": inv_id,
        "thread_id": thread_id,
        "invoice_hash": inv_hash,
        "idempotency_key": idem_key,
        "status": "queued",
    }


@app.post("/api/v1/invoices/upload")
async def upload_invoice(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    run_inline: bool = Query(default=True),
    user: AuthenticatedUser = Depends(require_roles("analyst", "controller")),
) -> dict[str, Any]:
    await _enforce_rate_limit(user.tenant_id)
    raw_bytes = await file.read()
    if len(raw_bytes) > MAX_PDF_BYTES:
        raise HTTPException(status_code=413, detail="PDF exceeds 10MB limit")
    if not raw_bytes.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Invalid file magic bytes; expected %PDF-")

    digest = hashlib.sha256(raw_bytes).hexdigest()[:16]
    dest = UPLOAD_DIR / f"{user.tenant_id}_{digest}_{Path(file.filename or 'invoice.pdf').name}"
    dest.write_bytes(raw_bytes)

    return _create_and_run_invoice(
        tenant_id=user.tenant_id,
        pdf_bytes=raw_bytes,
        filename=file.filename or "invoice.pdf",
        pdf_path=dest,
        run_inline=run_inline,
        background_tasks=background_tasks,
    )


@app.post("/api/v1/invoices/seed-run/{packet_id}")
async def run_seeded_packet(
    packet_id: str,
    background_tasks: BackgroundTasks,
    run_inline: bool = Query(default=True),
    user: AuthenticatedUser = Depends(require_roles("analyst", "controller")),
) -> dict[str, Any]:
    """Trigger reconciliation on a seeded benchmark packet (clean, variance, or adversarial)."""
    gt_path = Path("evals/corpus/ground_truth.json")
    if not gt_path.exists():
        raise HTTPException(status_code=404, detail="Seed corpus not generated")
    gt = json.loads(gt_path.read_text(encoding="utf-8"))
    pkt = next((p for p in gt["packets"] if p["packet_id"] == packet_id), None)
    if not pkt:
        raise HTTPException(status_code=404, detail=f"Packet {packet_id} not found")

    pdf_path = Path(pkt["pdf_rel_path"])
    raw_bytes = pdf_path.read_bytes()
    return _create_and_run_invoice(
        tenant_id=user.tenant_id,
        pdf_bytes=raw_bytes,
        filename=pdf_path.name,
        pdf_path=pdf_path,
        run_inline=run_inline,
        background_tasks=background_tasks,
    )


@app.get("/api/v1/invoices")
def list_invoices(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, le=500),
    user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    settings = get_settings()
    with psycopg.connect(settings.database_sync_url, row_factory=dict_row) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            if status_filter:
                cur.execute(
                    """
                    SELECT i.*, r.sla_due_at, r.token_budget_used, r.cost_usd, r.retrieval_plan
                    FROM invoices i
                    LEFT JOIN reconciliation_runs r ON r.invoice_id = i.id
                    WHERE i.tenant_id = %s AND i.status = %s
                    ORDER BY i.created_at DESC
                    LIMIT %s
                    """,
                    (user.tenant_id, status_filter, limit),
                )
            else:
                cur.execute(
                    """
                    SELECT i.*, r.sla_due_at, r.token_budget_used, r.cost_usd, r.retrieval_plan
                    FROM invoices i
                    LEFT JOIN reconciliation_runs r ON r.invoice_id = i.id
                    WHERE i.tenant_id = %s
                    ORDER BY i.created_at DESC
                    LIMIT %s
                    """,
                    (user.tenant_id, limit),
                )
            rows = [_json_safe(dict(r)) for r in cur.fetchall()]
    return {"items": rows, "count": len(rows)}


@app.get("/api/v1/invoices/{invoice_id}")
def get_invoice_detail(invoice_id: str, user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, Any]:
    settings = get_settings()
    with psycopg.connect(settings.database_sync_url, row_factory=dict_row) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT * FROM invoices WHERE id::text = %s AND tenant_id = %s LIMIT 1",
                (invoice_id, user.tenant_id),
            )
            inv = cur.fetchone()
            if not inv:
                raise HTTPException(status_code=404, detail="Invoice not found")

            cur.execute(
                "SELECT * FROM reconciliation_runs WHERE invoice_id::text = %s AND tenant_id = %s LIMIT 1",
                (invoice_id, user.tenant_id),
            )
            run = cur.fetchone()

            cur.execute(
                """
                SELECT * FROM audit_events
                WHERE invoice_id::text = %s AND tenant_id = %s
                ORDER BY created_at ASC
                """,
                (invoice_id, user.tenant_id),
            )
            audits = [_json_safe(dict(a)) for a in cur.fetchall()]

            cur.execute(
                """
                SELECT * FROM staged_ledger_entries
                WHERE invoice_id::text = %s AND tenant_id = %s
                ORDER BY created_at ASC
                """,
                (invoice_id, user.tenant_id),
            )
            staged = [_json_safe(dict(s)) for s in cur.fetchall()]

            po_data = None
            grns = []
            if inv.get("po_number"):
                cur.execute(
                    "SELECT * FROM purchase_orders WHERE tenant_id = %s AND po_number = %s LIMIT 1",
                    (user.tenant_id, inv["po_number"]),
                )
                po_row = cur.fetchone()
                if po_row:
                    po_data = _json_safe(dict(po_row))
                    cur.execute(
                        "SELECT * FROM po_lines WHERE tenant_id = %s AND po_id = %s ORDER BY line_number ASC",
                        (user.tenant_id, po_row["id"]),
                    )
                    po_data["lines"] = [_json_safe(dict(line_row)) for line_row in cur.fetchall()]
                    cur.execute(
                        "SELECT * FROM goods_receipts WHERE tenant_id = %s AND po_id = %s",
                        (user.tenant_id, po_row["id"]),
                    )
                    grns = [_json_safe(dict(g)) for g in cur.fetchall()]

    return {
        "invoice": _json_safe(dict(inv)),
        "run": _json_safe(dict(run)) if run else None,
        "purchase_order": po_data,
        "goods_receipts": grns,
        "audit_events": audits,
        "staged_entries": staged,
    }


@app.get("/api/v1/invoices/{invoice_id}/pdf")
def get_invoice_pdf(invoice_id: str, user: AuthenticatedUser = Depends(get_current_user)):
    settings = get_settings()
    with psycopg.connect(settings.database_sync_url, row_factory=dict_row) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT pdf_path FROM invoices WHERE id::text = %s AND tenant_id = %s LIMIT 1",
                (invoice_id, user.tenant_id),
            )
            row = cur.fetchone()
    if not row or not Path(row["pdf_path"]).exists():
        raise HTTPException(status_code=404, detail="Invoice PDF not found")
    return FileResponse(row["pdf_path"], media_type="application/pdf")


@app.get("/api/v1/runs/{thread_id}/trace")
def get_run_trace(thread_id: str, user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, Any]:
    settings = get_settings()
    with psycopg.connect(settings.database_sync_url, row_factory=dict_row) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT * FROM reconciliation_runs WHERE thread_id = %s AND tenant_id = %s LIMIT 1",
                (thread_id, user.tenant_id),
            )
            run = cur.fetchone()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    checkpoints = get_checkpoint_history(thread_id)
    # Build compact state diff timeline for time-travel inspector
    timeline = []
    for idx, snap in enumerate(reversed(checkpoints)):
        vals = snap["values"]
        timeline.append({
            "step": idx + 1,
            "checkpoint_id": snap["checkpoint_id"],
            "next_nodes": snap["next"],
            "status": vals.get("status", "running"),
            "retrieval_plan": vals.get("retrieval_plan", []),
            "evidence_grade": vals.get("evidence_grade"),
            "hitl_required": vals.get("hitl_required", False),
            "injection_flags": vals.get("injection_flags", []),
            "trace_events": vals.get("trace_events", []),
        })

    return {
        "thread_id": thread_id,
        "run": _json_safe(dict(run)),
        "checkpoint_count": len(timeline),
        "timeline": _json_safe(timeline),
    }


@app.get("/api/v1/runs/{thread_id}/stream")
async def stream_run_events(thread_id: str, user: AuthenticatedUser = Depends(get_current_user)):
    """SSE stream emitting live LangGraph node execution & checkpoint progress."""
    async def event_generator():
        last_sent_count = 0
        for _ in range(40):
            trace = await asyncio.to_thread(get_run_trace, thread_id, user)
            timeline = trace["timeline"]
            if len(timeline) > last_sent_count:
                for step_item in timeline[last_sent_count:]:
                    yield {"event": "checkpoint", "data": json.dumps(step_item)}
                last_sent_count = len(timeline)
            run_status = trace["run"]["status"]
            if run_status in ("completed", "awaiting_approval", "failed_safe"):
                yield {"event": "terminal", "data": json.dumps({"thread_id": thread_id, "status": run_status})}
                break
            await asyncio.sleep(0.4)

    return EventSourceResponse(event_generator())


@app.post("/api/v1/runs/{thread_id}/resume")
def resume_hitl_run(
    thread_id: str,
    body: ResumeRequest,
    user: AuthenticatedUser = Depends(require_roles("controller")),
) -> dict[str, Any]:
    """Controller-only Maker-Checker HITL resume endpoint invoking Command(resume=...)."""
    settings = get_settings()
    with psycopg.connect(settings.database_sync_url, row_factory=dict_row) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT i.id AS invoice_id, i.pdf_path, r.status AS run_status
                FROM reconciliation_runs r
                JOIN invoices i ON i.id = r.invoice_id
                WHERE r.thread_id = %s AND r.tenant_id = %s
                LIMIT 1
                """,
                (thread_id, user.tenant_id),
            )
            row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Reconciliation run not found")

    # Derive exact invoice_hash matching graph state
    history = get_checkpoint_history(thread_id)
    latest_vals = history[0]["values"] if history else {}
    inv_hash = latest_vals.get("invoice_hash") or compute_invoice_hash(
        user.tenant_id, Path(row["pdf_path"]).read_bytes()
    )

    approval_token = ""
    if body.status in ("approved", "edited_approved"):
        approval_token = issue_approval_token(
            thread_id=thread_id,
            invoice_hash=inv_hash,
            actor_id=user.user_id,
            actor_role=user.role,
            decision=body.status,
        )

    resume_payload = {
        "status": body.status,
        "actor_id": user.user_id,
        "actor_role": user.role,
        "note": body.note,
        "approval_token": approval_token,
        "edited_action": body.edited_action or {},
    }
    final_state = resume_recon_graph(thread_id=thread_id, resume_payload=resume_payload)
    return {
        "resumed": True,
        "thread_id": thread_id,
        "status": final_state.get("status", "completed"),
        "decision": body.status,
        "actor_id": user.user_id,
    }


@app.get("/api/v1/msas")
def list_msas(user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, Any]:
    settings = get_settings()
    with psycopg.connect(settings.database_sync_url, row_factory=dict_row) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT doc_id, vendor_code, title, effective_date, expiration_date, total_pages, tree_json FROM msa_trees WHERE tenant_id = %s",
                (user.tenant_id,),
            )
            trees = [_json_safe(dict(r)) for r in cur.fetchall()]
    return {"items": trees}


@app.get("/api/v1/msas/{doc_id}")
def get_msa_detail(doc_id: str, user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, Any]:
    settings = get_settings()
    with psycopg.connect(settings.database_sync_url, row_factory=dict_row) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT * FROM msa_trees WHERE tenant_id = %s AND doc_id = %s LIMIT 1",
                (user.tenant_id, doc_id),
            )
            tree = cur.fetchone()
            if not tree:
                raise HTTPException(status_code=404, detail="MSA not found")
            cur.execute(
                "SELECT * FROM msa_sections WHERE tenant_id = %s AND doc_id = %s ORDER BY page_start ASC, section_id ASC",
                (user.tenant_id, doc_id),
            )
            sections = [_json_safe(dict(s)) for s in cur.fetchall()]
    return {"tree": _json_safe(dict(tree)), "sections": sections}


@app.get("/api/v1/observability/metrics")
def get_observability_metrics(user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, Any]:
    settings = get_settings()
    with psycopg.connect(settings.database_sync_url, row_factory=dict_row) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT status, COUNT(*) AS cnt, COALESCE(SUM(ABS(variance_usd)), 0) AS abs_var_sum
                FROM invoices
                WHERE tenant_id = %s
                GROUP BY status
                """,
                (user.tenant_id,),
            )
            status_counts = [_json_safe(dict(r)) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT COUNT(*) AS total_runs,
                       COALESCE(AVG(cost_usd), 0) AS avg_cost_usd,
                       COALESCE(AVG(token_budget_used), 0) AS avg_tokens
                FROM reconciliation_runs
                WHERE tenant_id = %s
                """,
                (user.tenant_id,),
            )
            run_stats = _json_safe(dict(cur.fetchone() or {}))

            cur.execute(
                """
                SELECT COUNT(*) AS blocked_injections
                FROM audit_events
                WHERE tenant_id = %s AND event_type = 'PROMPT_INJECTION_DETECTED'
                """,
                (user.tenant_id,),
            )
            inj_stats = _json_safe(dict(cur.fetchone() or {}))

    ablation_path = Path("evals/results/retrieval_ablation.json")
    eval_path = Path("evals/results/eval_summary.json")
    return {
        "status_breakdown": status_counts,
        "run_stats": run_stats,
        "security_stats": inj_stats,
        "retrieval_ablation": json.loads(ablation_path.read_text(encoding="utf-8")) if ablation_path.exists() else None,
        "eval_summary": json.loads(eval_path.read_text(encoding="utf-8")) if eval_path.exists() else None,
    }
