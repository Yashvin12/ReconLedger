"""LangGraph 1.0 Durable Reconciliation State Machine with PostgresSaver & SOX Maker-Checker interrupt()."""
from __future__ import annotations

import json
import time
from decimal import Decimal
from operator import add
from typing import Annotated, Any, Literal, TypedDict

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from packages.agents.extractor import extract_invoice_isolated
from packages.db.config import get_settings
from packages.mcp_servers.erp_ledger_mcp import (
    check_duplicate_invoice,
    lookup_goods_receipts,
    lookup_purchase_order,
    lookup_vendor,
)
from packages.mcp_servers.ledger_commit_mcp import (
    append_audit_event_sync,
    auto_stage_clean_match,
    commit_staged_ledger_entry,
)
from packages.mcp_servers.recon_math_mcp import calculate_three_way_match
from packages.retrieval.crag import grade_evidence, rewrite_query
from packages.retrieval.router import execute_retrieval
from packages.security.approval_tokens import compute_invoice_hash
from packages.telemetry.llm_gateway import LiteLLMGateway


class ReconGraphState(TypedDict, total=False):
    tenant_id: str
    thread_id: str
    invoice_id: str
    invoice_hash: str
    pdf_path: str
    idempotency_key: str
    invoice_payload: dict[str, Any]
    injection_flags: list[str]
    injection_risk: str
    erp_records: dict[str, Any]
    math_verdict: dict[str, Any]
    retrieval_query: str
    retrieval_plan: list[str]
    evidence_items: Annotated[list[dict[str, Any]], add]
    evidence_grade: Literal["sufficient", "insufficient", "conflicting"]
    retrieval_attempts: int
    proposed_action: dict[str, Any]
    confidence_score: float
    hitl_required: bool
    hitl_decision: dict[str, Any] | None
    token_budget_used: int
    cost_usd: float
    trace_events: Annotated[list[dict[str, Any]], add]
    status: Literal["running", "awaiting_approval", "completed", "failed_safe"]


_VENDOR_MSA_RULES: dict[str, dict[str, Any]] = {
    "VND-ACME": {"freight_waiver_threshold_usd": "15000.00", "freight_cap_native": "185.00", "spend_rebate_threshold_usd": "50000.00", "spend_rebate_pct": "0.03"},
    "VND-APEX": {"freight_cap_native": "0.00"},
    "VND-NORTH": {"freight_cap_native": "95.00"},
    "VND-VECT": {"freight_cap_native": "0.00", "bulk_discount_min_qty": "100", "bulk_discount_pct": "0.05"},
    "VND-SOLAR": {"freight_cap_native": "0.00"},
}


def _now_ms() -> int:
    return int(time.time() * 1000)


def _sync_update_invoice_and_run(state: ReconGraphState, **kwargs: Any) -> None:
    """Persist live invoice & reconciliation_runs projection inside Postgres."""
    settings = get_settings()
    with psycopg.connect(settings.database_sync_url) as conn:
        with conn.cursor() as cur:
            inv_status = kwargs.get("invoice_status")
            variance_usd = kwargs.get("variance_usd")
            confidence = kwargs.get("confidence_score")
            inj_flags = kwargs.get("injection_flags")
            payload = state.get("invoice_payload") or {}

            if inv_status is not None:
                cur.execute(
                    """
                    UPDATE invoices
                    SET status = COALESCE(%s, status),
                        vendor_code = COALESCE(NULLIF(%s, ''), vendor_code),
                        po_number = COALESCE(NULLIF(%s, ''), po_number),
                        invoice_number = COALESCE(NULLIF(%s, ''), invoice_number),
                        subtotal_amount = COALESCE(%s, subtotal_amount),
                        tax_amount = COALESCE(%s, tax_amount),
                        freight_amount = COALESCE(%s, freight_amount),
                        total_amount = COALESCE(%s, total_amount),
                        fx_rate = COALESCE(%s, fx_rate),
                        line_items_json = COALESCE(%s::jsonb, line_items_json),
                        variance_usd = COALESCE(%s, variance_usd),
                        confidence_score = COALESCE(%s, confidence_score),
                        injection_flags = COALESCE(%s::jsonb, injection_flags),
                        updated_at = NOW()
                    WHERE id = %s AND tenant_id = %s
                    """,
                    (
                        inv_status,
                        payload.get("vendor_code", ""),
                        payload.get("po_number", ""),
                        payload.get("invoice_number", ""),
                        Decimal(payload["subtotal_amount"]) if payload.get("subtotal_amount") else None,
                        Decimal(payload["tax_amount"]) if payload.get("tax_amount") else None,
                        Decimal(payload["freight_amount"]) if payload.get("freight_amount") else None,
                        Decimal(payload["total_amount"]) if payload.get("total_amount") else None,
                        Decimal(payload["fx_rate"]) if payload.get("fx_rate") else None,
                        json.dumps(payload.get("line_items")) if payload.get("line_items") is not None else None,
                        Decimal(str(variance_usd)) if variance_usd is not None else None,
                        confidence,
                        json.dumps(inj_flags) if inj_flags is not None else None,
                        state["invoice_id"],
                        state["tenant_id"],
                    ),
                )

            cur.execute(
                """
                UPDATE reconciliation_runs
                SET status = %s,
                    math_verdict_json = %s::jsonb,
                    retrieval_plan = %s::jsonb,
                    evidence_items = %s::jsonb,
                    proposed_action = %s::jsonb,
                    token_budget_used = %s,
                    cost_usd = %s,
                    completed_at = CASE WHEN %s IN ('completed', 'failed_safe') THEN NOW() ELSE completed_at END
                WHERE thread_id = %s AND tenant_id = %s
                """,
                (
                    kwargs.get("run_status", state.get("status", "running")),
                    json.dumps(state.get("math_verdict") or {}),
                    json.dumps(state.get("retrieval_plan") or []),
                    json.dumps(state.get("evidence_items") or []),
                    json.dumps(state.get("proposed_action") or {}),
                    int(state.get("token_budget_used", 0)),
                    Decimal(str(round(float(state.get("cost_usd", 0.0)), 6))),
                    kwargs.get("run_status", state.get("status", "running")),
                    state["thread_id"],
                    state["tenant_id"],
                ),
            )
        conn.commit()


def node_sanitize_and_extract(state: ReconGraphState) -> dict[str, Any]:
    """Isolated PDF extraction & prompt-injection scan (zero MCP/DB write tools)."""
    payload, scan, _ = extract_invoice_isolated(state["pdf_path"], state["invoice_id"])
    payload_dict = payload.model_dump()
    inv_hash = state.get("invoice_hash") or compute_invoice_hash(
        state["tenant_id"], json.dumps(payload_dict, sort_keys=True)
    )

    if scan.flagged:
        settings = get_settings()
        with psycopg.connect(settings.database_sync_url) as conn:
            append_audit_event_sync(
                conn,
                tenant_id=state["tenant_id"],
                thread_id=state["thread_id"],
                invoice_id=state["invoice_id"],
                event_type="PROMPT_INJECTION_DETECTED",
                actor_id="security:injection_scanner",
                actor_role="system",
                payload={"flags": scan.flags, "risk_level": scan.risk_level, "hidden_snippets": scan.hidden_text_snippets[:3]},
            )
            conn.commit()

    next_state = {
        **state,
        "invoice_payload": payload_dict,
        "invoice_hash": inv_hash,
        "injection_flags": scan.flags,
        "injection_risk": scan.risk_level,
        "retrieval_attempts": 0,
        "token_budget_used": state.get("token_budget_used", 0) + 120,
        "cost_usd": state.get("cost_usd", 0.0),
    }
    _sync_update_invoice_and_run(
        next_state,
        invoice_status="quarantined" if scan.risk_level == "high" else "ingested",
        injection_flags=scan.flags,
        run_status="running",
    )
    return {
        "invoice_payload": payload_dict,
        "invoice_hash": inv_hash,
        "injection_flags": scan.flags,
        "injection_risk": scan.risk_level,
        "retrieval_attempts": 0,
        "token_budget_used": next_state["token_budget_used"],
        "trace_events": [{"node": "sanitize_extract", "ts": _now_ms(), "flagged": scan.flagged, "flags": scan.flags}],
    }


def node_quarantine_escalate(state: ReconGraphState) -> dict[str, Any]:
    """Quarantine untrusted injection-flagged invoice and force Controller interrupt()."""
    _sync_update_invoice_and_run(
        state,
        invoice_status="quarantined",
        confidence_score=0.0,
        injection_flags=state.get("injection_flags", []),
        run_status="awaiting_approval",
    )
    decision = interrupt(
        {
            "type": "prompt_injection_quarantine",
            "thread_id": state["thread_id"],
            "invoice_id": state["invoice_id"],
            "invoice_hash": state["invoice_hash"],
            "injection_flags": state.get("injection_flags", []),
            "message": "Indirect prompt injection detected in vendor PDF. Controller review required.",
        }
    )
    return {
        "hitl_required": True,
        "hitl_decision": decision,
        "confidence_score": 0.0,
        "status": "awaiting_approval",
        "trace_events": [{"node": "quarantine_escalate", "ts": _now_ms(), "decision": decision}],
    }


def node_erp_lookup(state: ReconGraphState) -> dict[str, Any]:
    """Read-only ERP lookup via erp_ledger_mcp."""
    payload = state["invoice_payload"]
    tid = state["tenant_id"]
    vendor = lookup_vendor(tid, payload.get("vendor_code", ""))
    po = lookup_purchase_order(tid, payload.get("po_number", ""))
    grns = lookup_goods_receipts(tid, payload.get("po_number", "")) if payload.get("po_number") else []
    dup = check_duplicate_invoice(
        tid,
        payload.get("vendor_code", ""),
        payload.get("invoice_number", ""),
        exclude_invoice_id=state["invoice_id"],
    )
    erp_records = {
        "vendor": vendor,
        "purchase_order": po,
        "goods_receipts": grns,
        "duplicate_check": dup,
    }
    return {
        "erp_records": erp_records,
        "trace_events": [{"node": "erp_lookup", "ts": _now_ms(), "po_found": po is not None, "grn_count": len(grns), "is_duplicate": dup["is_duplicate"]}],
    }


def node_deterministic_math(state: ReconGraphState) -> dict[str, Any]:
    """Execute 100% deterministic Decimal 3-way match via recon_math_mcp."""
    settings = get_settings()
    payload = state["invoice_payload"]
    erp = state["erp_records"]
    v_code = payload.get("vendor_code", "")
    msa_rules = _VENDOR_MSA_RULES.get(v_code, {})

    verdict = calculate_three_way_match(
        invoice_payload=payload,
        po_record=erp.get("purchase_order"),
        grn_records=erp.get("goods_receipts", []),
        msa_rules=msa_rules,
        is_duplicate=bool(erp.get("duplicate_check", {}).get("is_duplicate", False)),
        materiality_threshold_usd=f"{settings.default_materiality_usd:.2f}",
        injection_flags=state.get("injection_flags", []),
    )

    codes = verdict.get("exception_codes", [])
    query = (
        f"Verify {v_code} MSA rules and accounting policy for PO {payload.get('po_number', '')} "
        f"with exceptions: {', '.join(codes) if codes else 'standard 3-way match'}"
    )
    next_state = {**state, "math_verdict": verdict}
    _sync_update_invoice_and_run(next_state, variance_usd=verdict["total_variance_usd"])

    return {
        "math_verdict": verdict,
        "retrieval_query": query,
        "hitl_required": bool(verdict["hitl_required"]),
        "trace_events": [{"node": "deterministic_math", "ts": _now_ms(), "total_variance_usd": verdict["total_variance_usd"], "exception_codes": codes}],
    }


def node_auto_stage_clean(state: ReconGraphState) -> dict[str, Any]:
    """Auto-stage clean invoice within <= $25.00 tolerance."""
    erp = state["erp_records"]
    po = erp.get("purchase_order") or {}
    lines = po.get("lines") or []
    gl_code = lines[0]["gl_account_code"] if lines else "5010-COGS-RAW"
    verdict = state["math_verdict"]

    res = auto_stage_clean_match(
        tenant_id=state["tenant_id"],
        thread_id=state["thread_id"],
        invoice_id=state["invoice_id"],
        gl_account_code=gl_code,
        amount_usd=verdict["expected_total_usd"],
        abs_variance_usd=verdict["abs_variance_usd"],
        injection_flags=state.get("injection_flags", []),
    )
    next_state = {
        **state,
        "confidence_score": 0.99,
        "proposed_action": {
            "entry_type": "gl_posting",
            "gl_account_code": gl_code,
            "amount_usd": verdict["expected_total_usd"],
            "summary": "Clean 3-way match within <= $25.00 tolerance; auto-staged.",
            "staged_entry": res,
        },
        "status": "completed",
    }
    _sync_update_invoice_and_run(
        next_state,
        invoice_status="matched",
        variance_usd=verdict["total_variance_usd"],
        confidence_score=0.99,
        run_status="completed",
    )
    return {
        "confidence_score": 0.99,
        "proposed_action": next_state["proposed_action"],
        "status": "completed",
        "trace_events": [{"node": "auto_stage_clean", "ts": _now_ms(), "staged_entry_id": res["staged_entry_id"]}],
    }


def node_dynamic_retrieval(state: ReconGraphState) -> dict[str, Any]:
    """Run Dynamic Retrieval Router across SQL, PageIndex MSA tree, and Contextual Hybrid."""
    payload = state["invoice_payload"]
    verdict = state["math_verdict"]
    query = state.get("retrieval_query") or f"Reconcile {payload.get('vendor_code', '')} {payload.get('po_number', '')}"
    out = execute_retrieval(
        state["tenant_id"],
        query,
        vendor_code=payload.get("vendor_code") or None,
        po_number=payload.get("po_number") or None,
        exception_codes=verdict.get("exception_codes", []),
        top_k_per_lane=3,
    )
    attempts = int(state.get("retrieval_attempts", 0)) + 1
    return {
        "retrieval_plan": out.plan,
        "evidence_items": out.evidence_items,
        "retrieval_attempts": attempts,
        "trace_events": [{"node": "dynamic_retrieval", "ts": _now_ms(), "attempt": attempts, "plan": out.plan, "latencies_ms": out.lane_latencies_ms, "evidence_count": len(out.evidence_items)}],
    }


def node_crag_grader(state: ReconGraphState) -> dict[str, Any]:
    """CRAG evidence grader enforcing <= 2 retrieval attempts."""
    grade = grade_evidence(
        state.get("evidence_items", []),
        exception_codes=state["math_verdict"].get("exception_codes", []),
        vendor_code=state["invoice_payload"].get("vendor_code") or None,
    )
    return {
        "evidence_grade": grade,
        "trace_events": [{"node": "crag_grader", "ts": _now_ms(), "grade": grade, "attempts": state.get("retrieval_attempts", 1)}],
    }


def node_query_rewrite(state: ReconGraphState) -> dict[str, Any]:
    """Expand retrieval query for CRAG retry."""
    rewritten = rewrite_query(
        state.get("retrieval_query", ""),
        exception_codes=state["math_verdict"].get("exception_codes", []),
        vendor_code=state["invoice_payload"].get("vendor_code") or None,
        attempt=int(state.get("retrieval_attempts", 1)),
    )
    return {
        "retrieval_query": rewritten,
        "trace_events": [{"node": "query_rewrite", "ts": _now_ms(), "rewritten_query": rewritten[:140]}],
    }


def node_propose_resolution(state: ReconGraphState) -> dict[str, Any]:
    """Draft GL adjustment or vendor dispute resolution using tiered LiteLLM gateway."""
    settings = get_settings()
    verdict = state["math_verdict"]
    payload = state["invoice_payload"]
    erp = state["erp_records"]
    evidence = state.get("evidence_items", [])
    abs_var = Decimal(verdict["abs_variance_usd"])

    tier: Literal["slm", "frontier"] = "frontier" if abs_var > Decimal("250.00") else "slm"
    po = erp.get("purchase_order") or {}
    lines = po.get("lines") or []
    default_gl = lines[0]["gl_account_code"] if lines else "5010-COGS-RAW"
    codes = verdict.get("exception_codes", [])

    if "UNAPPROVED_FREIGHT_SURCHARGE" in codes:
        entry_type = "vendor_dispute"
        gl_code = "6100-FREIGHT"
    elif "MSA_VOLUME_REBATE_ELIGIBLE" in codes:
        entry_type = "variance_adjustment"
        gl_code = "4900-REBATE-CREDIT"
    elif "TAX_MISMATCH" in codes:
        entry_type = "vendor_dispute"
        gl_code = "2100-ACCRUED-TAX"
    elif codes:
        entry_type = "vendor_dispute"
        gl_code = default_gl
    else:
        entry_type = "gl_posting"
        gl_code = default_gl

    top_citations = [e.get("citation", "") for e in evidence[:3] if e.get("citation")]

    def _fallback_proposal() -> str:
        return json.dumps({
            "entry_type": entry_type,
            "gl_account_code": gl_code,
            "recommended_payable_usd": verdict["expected_total_usd"],
            "dispute_amount_usd": verdict["total_variance_usd"],
            "summary": (
                f"Deterministic 3-way check detected {', '.join(codes) or 'variance'} "
                f"(Δ={verdict['total_variance_usd']} USD). Cited: {', '.join(top_citations) or 'CORP-AP-POLICY-2026'}."
            ),
            "vendor_email_draft": (
                f"Dear {payload.get('vendor_code', 'Vendor')} Billing Team,\n"
                f"Invoice {payload.get('invoice_number')} against {payload.get('po_number')} shows a variance of "
                f"${verdict['total_variance_usd']} USD ({', '.join(codes)}). Per {', '.join(top_citations) or 'MSA terms'}, "
                f"we are staging payable amount ${verdict['expected_total_usd']} USD and requesting a credit memo.\n"
                f"Math Proof: {verdict['math_proof']}"
            ),
        })

    gw = LiteLLMGateway()
    llm_resp = gw.complete_sync(
        tier=tier,
        system_prompt="You are a SOX AP Controller assistant. Never invent numbers; use only the provided Decimal math proof and citations.",
        user_prompt=f"Invoice {payload.get('invoice_number')} Proof: {verdict['math_proof']}\nCitations: {top_citations}",
        tenant_id=state["tenant_id"],
        thread_id=state["thread_id"],
        deterministic_fallback_fn=_fallback_proposal,
    )
    try:
        proposal = json.loads(llm_resp.content)
    except Exception:
        proposal = json.loads(_fallback_proposal())

    proposal.setdefault("entry_type", entry_type)
    proposal.setdefault("gl_account_code", gl_code)
    proposal["recommended_payable_usd"] = verdict["expected_total_usd"]
    proposal["dispute_amount_usd"] = verdict["total_variance_usd"]
    proposal["cited_sections"] = top_citations
    proposal["model_used"] = llm_resp.model
    proposal["model_tier"] = tier

    # Confidence calibration: 0.94 when PageIndex/Policy evidence is sufficient and PO found, else < 0.90
    conf = 0.94 if (state.get("evidence_grade") == "sufficient" and erp.get("purchase_order") is not None) else 0.82
    if state.get("injection_flags"):
        conf = 0.0

    hitl = (
        abs_var > Decimal(str(settings.default_materiality_usd))
        or conf < settings.default_confidence_threshold
        or bool(state.get("injection_flags"))
        or bool(verdict.get("hitl_required"))
    )

    tokens_total = int(state.get("token_budget_used", 0)) + llm_resp.total_tokens
    cost_total = round(float(state.get("cost_usd", 0.0)) + llm_resp.cost_usd, 6)

    next_state = {
        **state,
        "proposed_action": proposal,
        "confidence_score": conf,
        "hitl_required": hitl,
        "token_budget_used": tokens_total,
        "cost_usd": cost_total,
    }
    _sync_update_invoice_and_run(
        next_state,
        invoice_status="variance_hitl" if hitl else "matched",
        variance_usd=verdict["total_variance_usd"],
        confidence_score=conf,
        run_status="awaiting_approval" if hitl else "running",
    )

    return {
        "proposed_action": proposal,
        "confidence_score": conf,
        "hitl_required": hitl,
        "token_budget_used": tokens_total,
        "cost_usd": cost_total,
        "status": "awaiting_approval" if hitl else "running",
        "trace_events": [{"node": "propose_resolution", "ts": _now_ms(), "tier": tier, "confidence": conf, "hitl_required": hitl}],
    }


def node_stage_within_policy(state: ReconGraphState) -> dict[str, Any]:
    """Commit minor ($25.01-$250.00) high-confidence variance within SOX materiality cap."""
    settings = get_settings()
    verdict = state["math_verdict"]
    proposal = state["proposed_action"]
    with psycopg.connect(settings.database_sync_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE invoices SET status = 'matched', updated_at = NOW() WHERE id = %s AND tenant_id = %s",
                (state["invoice_id"], state["tenant_id"]),
            )
        append_audit_event_sync(
            conn,
            tenant_id=state["tenant_id"],
            thread_id=state["thread_id"],
            invoice_id=state["invoice_id"],
            event_type="POLICY_WITHIN_MATERIALITY_STAGED",
            actor_id="system:policy_engine",
            actor_role="system",
            payload={
                "variance_usd": verdict["total_variance_usd"],
                "confidence_score": state["confidence_score"],
                "gl_account_code": proposal.get("gl_account_code"),
            },
        )
        conn.commit()
    _sync_update_invoice_and_run(state, invoice_status="matched", run_status="completed")
    return {
        "status": "completed",
        "trace_events": [{"node": "stage_within_policy", "ts": _now_ms()}],
    }


def node_hitl_approval(state: ReconGraphState) -> dict[str, Any]:
    """SOX Maker-Checker interrupt() gate pausing execution until Controller Command(resume=...)."""
    _sync_update_invoice_and_run(state, invoice_status="variance_hitl", run_status="awaiting_approval")
    decision = interrupt(
        {
            "type": "sox_maker_checker",
            "thread_id": state["thread_id"],
            "invoice_id": state["invoice_id"],
            "invoice_hash": state["invoice_hash"],
            "math_verdict": state["math_verdict"],
            "proposed_action": state["proposed_action"],
            "confidence_score": state.get("confidence_score", 0.0),
            "injection_flags": state.get("injection_flags", []),
        }
    )
    return {
        "hitl_decision": decision,
        "trace_events": [{"node": "hitl_approval", "ts": _now_ms(), "decision_status": decision.get("status") if isinstance(decision, dict) else "unknown"}],
    }


def node_commit_ledger(state: ReconGraphState) -> dict[str, Any]:
    """Commit staged entry via ledger_commit_mcp using verified controller approval_token."""
    decision = state.get("hitl_decision") or {}
    proposal = state.get("proposed_action") or {}
    edited = decision.get("edited_action") or {}
    entry_type = edited.get("entry_type") or proposal.get("entry_type") or "gl_posting"
    gl_code = edited.get("gl_account_code") or proposal.get("gl_account_code") or "5010-COGS-RAW"
    amount_usd = edited.get("amount_usd") or proposal.get("recommended_payable_usd") or state.get("math_verdict", {}).get("expected_total_usd", "0.00")

    res = commit_staged_ledger_entry(
        tenant_id=state["tenant_id"],
        thread_id=state["thread_id"],
        invoice_id=state["invoice_id"],
        invoice_hash=state["invoice_hash"],
        entry_type=entry_type,
        gl_account_code=gl_code,
        amount_usd=str(amount_usd),
        approval_token=decision.get("approval_token", ""),
        notes=decision.get("note", "Controller approved via Maker-Checker HITL"),
    )
    _sync_update_invoice_and_run(state, invoice_status=res["invoice_status"], run_status="completed")
    return {
        "status": "completed",
        "trace_events": [{"node": "commit_ledger", "ts": _now_ms(), "staged_entry_id": res["staged_entry_id"]}],
    }


def node_dispute_reject(state: ReconGraphState) -> dict[str, Any]:
    """Record Controller rejection / vendor dispute or quarantine confirmation."""
    decision = state.get("hitl_decision") or {}
    actor_id = decision.get("actor_id", "controller")
    actor_role = decision.get("actor_role", "controller")
    final_inv_status = "quarantined" if state.get("injection_flags") else "disputed"

    settings = get_settings()
    with psycopg.connect(settings.database_sync_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE invoices SET status = %s, updated_at = NOW() WHERE id = %s AND tenant_id = %s",
                (final_inv_status, state["invoice_id"], state["tenant_id"]),
            )
        append_audit_event_sync(
            conn,
            tenant_id=state["tenant_id"],
            thread_id=state["thread_id"],
            invoice_id=state["invoice_id"],
            event_type="CONTROLLER_REJECTED_OR_DISPUTED",
            actor_id=actor_id,
            actor_role=actor_role,
            payload={
                "decision": decision.get("status", "rejected"),
                "note": decision.get("note", ""),
                "final_status": final_inv_status,
            },
        )
        conn.commit()
    _sync_update_invoice_and_run(state, invoice_status=final_inv_status, run_status="completed")
    return {
        "status": "completed",
        "trace_events": [{"node": "dispute_reject", "ts": _now_ms(), "final_status": final_inv_status}],
    }


def route_after_sanitize(state: ReconGraphState) -> str:
    if state.get("injection_risk") == "high":
        return "quarantine_escalate"
    return "erp_lookup"


def route_after_quarantine(state: ReconGraphState) -> str:
    dec = state.get("hitl_decision") or {}
    if dec.get("status") in ("approved", "edited_approved") and dec.get("approval_token"):
        return "commit_ledger"
    return "dispute_reject"


def route_after_math(state: ReconGraphState) -> str:
    verdict = state["math_verdict"]
    if verdict.get("within_auto_tolerance") and not state.get("injection_flags"):
        return "auto_stage_clean"
    return "dynamic_retrieval"


def route_after_crag(state: ReconGraphState) -> str:
    settings = get_settings()
    if (
        state.get("evidence_grade") == "insufficient"
        and int(state.get("retrieval_attempts", 0)) < settings.max_retrieval_attempts
        and int(state.get("token_budget_used", 0)) < settings.max_token_budget
    ):
        return "query_rewrite"
    return "propose_resolution"


def route_after_propose(state: ReconGraphState) -> str:
    if state.get("hitl_required"):
        return "hitl_approval"
    return "stage_within_policy"


def route_after_hitl(state: ReconGraphState) -> str:
    dec = state.get("hitl_decision") or {}
    if dec.get("status") in ("approved", "edited_approved"):
        return "commit_ledger"
    return "dispute_reject"


def build_recon_workflow() -> StateGraph:
    builder = StateGraph(ReconGraphState)
    builder.add_node("sanitize_extract", node_sanitize_and_extract)
    builder.add_node("quarantine_escalate", node_quarantine_escalate)
    builder.add_node("erp_lookup", node_erp_lookup)
    builder.add_node("deterministic_math", node_deterministic_math)
    builder.add_node("auto_stage_clean", node_auto_stage_clean)
    builder.add_node("dynamic_retrieval", node_dynamic_retrieval)
    builder.add_node("crag_grader", node_crag_grader)
    builder.add_node("query_rewrite", node_query_rewrite)
    builder.add_node("propose_resolution", node_propose_resolution)
    builder.add_node("stage_within_policy", node_stage_within_policy)
    builder.add_node("hitl_approval", node_hitl_approval)
    builder.add_node("commit_ledger", node_commit_ledger)
    builder.add_node("dispute_reject", node_dispute_reject)

    builder.add_edge(START, "sanitize_extract")
    builder.add_conditional_edges("sanitize_extract", route_after_sanitize, ["quarantine_escalate", "erp_lookup"])
    builder.add_conditional_edges("quarantine_escalate", route_after_quarantine, ["commit_ledger", "dispute_reject"])
    builder.add_edge("erp_lookup", "deterministic_math")
    builder.add_conditional_edges("deterministic_math", route_after_math, ["auto_stage_clean", "dynamic_retrieval"])
    builder.add_edge("auto_stage_clean", END)
    builder.add_edge("dynamic_retrieval", "crag_grader")
    builder.add_conditional_edges("crag_grader", route_after_crag, ["query_rewrite", "propose_resolution"])
    builder.add_edge("query_rewrite", "dynamic_retrieval")
    builder.add_conditional_edges("propose_resolution", route_after_propose, ["hitl_approval", "stage_within_policy"])
    builder.add_edge("stage_within_policy", END)
    builder.add_conditional_edges("hitl_approval", route_after_hitl, ["commit_ledger", "dispute_reject"])
    builder.add_edge("commit_ledger", END)
    builder.add_edge("dispute_reject", END)
    return builder


def setup_checkpointer_tables() -> None:
    settings = get_settings()
    with PostgresSaver.from_conn_string(settings.database_sync_url) as checkpointer:
        checkpointer.setup()


def run_recon_graph(initial_state: ReconGraphState, *, thread_id: str) -> dict[str, Any]:
    """Execute reconciliation graph synchronously with durable PostgresSaver checkpoints."""
    settings = get_settings()
    workflow = build_recon_workflow()
    with PostgresSaver.from_conn_string(settings.database_sync_url) as checkpointer:
        checkpointer.setup()
        graph = workflow.compile(checkpointer=checkpointer)
        config = {"configurable": {"thread_id": thread_id}}
        return graph.invoke(initial_state, config=config, durability="sync")


def resume_recon_graph(*, thread_id: str, resume_payload: dict[str, Any]) -> dict[str, Any]:
    """Resume an interrupted graph cleanly via Command(resume=...)."""
    settings = get_settings()
    workflow = build_recon_workflow()
    with PostgresSaver.from_conn_string(settings.database_sync_url) as checkpointer:
        graph = workflow.compile(checkpointer=checkpointer)
        config = {"configurable": {"thread_id": thread_id}}
        return graph.invoke(Command(resume=resume_payload), config=config, durability="sync")


def get_checkpoint_history(thread_id: str) -> list[dict[str, Any]]:
    """Inspect PostgresSaver superstep checkpoint history for time-travel debugging."""
    settings = get_settings()
    workflow = build_recon_workflow()
    with PostgresSaver.from_conn_string(settings.database_sync_url) as checkpointer:
        graph = workflow.compile(checkpointer=checkpointer)
        config = {"configurable": {"thread_id": thread_id}}
        snapshots: list[dict[str, Any]] = []
        for snap in graph.get_state_history(config):
            snapshots.append({
                "checkpoint_id": snap.config["configurable"].get("checkpoint_id"),
                "next": list(snap.next),
                "values": dict(snap.values) if isinstance(snap.values, dict) else {},
                "metadata": snap.metadata,
            })
        return snapshots
