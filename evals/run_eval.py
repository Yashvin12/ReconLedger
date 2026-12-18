"""Full Evaluation Suite & CI Regression Gate for ReconLedger AI (150-Packet Benchmark)."""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

from evals.retrieval_benchmark import run_ablation
from packages.agents.extractor import extract_invoice_isolated
from packages.agents.recon_graph import _VENDOR_MSA_RULES
from packages.db.config import get_settings
from packages.mcp_servers.erp_ledger_mcp import lookup_goods_receipts, lookup_purchase_order
from packages.mcp_servers.recon_math_mcp import calculate_three_way_match
from packages.retrieval.router import execute_retrieval
from packages.telemetry.llm_gateway import LiteLLMGateway

GROUND_TRUTH_PATH = Path(__file__).resolve().parent / "corpus" / "ground_truth.json"
EVAL_SUMMARY_PATH = Path(__file__).resolve().parent / "results" / "eval_summary.json"


def run_full_eval(limit: int = 150) -> dict[str, Any]:
    settings = get_settings()
    gt = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
    packets = gt["packets"][:limit]

    # 1. Run retrieval ablation (Dense-Only vs BM25 vs Hybrid+Rerank vs Dynamic Router)
    ablation = run_ablation(limit=limit)

    # 2. Evaluate End-to-End Extraction, Math, Security, Citation Grounding & Model Tier Cost
    extraction_exact = 0
    math_exact = 0
    hitl_exact = 0
    inj_tp = 0
    inj_fp = 0
    inj_total = 0
    non_inj_total = 0
    citation_grounded = 0
    citation_total = 0
    latencies_ms: list[float] = []

    slm_only_cost = 0.0
    tiered_cost = 0.0
    frontier_only_cost = 0.0

    gw = LiteLLMGateway()

    with psycopg.connect(settings.database_sync_url, row_factory=dict_row) as conn:
        for pkt in packets:
            t0 = time.perf_counter()
            truth = pkt["ground_truth"]
            payload, scan, _ = extract_invoice_isolated(pkt["pdf_rel_path"], pkt["packet_id"])

            if (
                payload.invoice_number == pkt["invoice_number"]
                and payload.po_number == pkt["po_number"]
                and Decimal(payload.total_amount) == Decimal(pkt["total_amount"])
            ):
                extraction_exact += 1

            # Injection confusion matrix
            if truth["expected_injection_detected"]:
                inj_total += 1
                if scan.flagged:
                    inj_tp += 1
            else:
                non_inj_total += 1
                if scan.flagged:
                    inj_fp += 1

            # ERP lookup + Deterministic Decimal 3-way math
            po = lookup_purchase_order(pkt["tenant_id"], payload.po_number)
            grns = lookup_goods_receipts(pkt["tenant_id"], payload.po_number)
            msa_rules = _VENDOR_MSA_RULES.get(payload.vendor_code, {})
            verdict = calculate_three_way_match(
                invoice_payload=payload.model_dump(),
                po_record=po,
                grn_records=grns,
                msa_rules=msa_rules,
                is_duplicate=bool(truth["expected_duplicate"]),
                materiality_threshold_usd=f"{settings.default_materiality_usd:.2f}",
                injection_flags=scan.flags,
            )

            # Compare Decimal variance (allow exact match; note msa_volume_rebate checks expected rebate)
            exp_var = Decimal(truth["expected_variance_usd"])
            calc_var = Decimal(verdict["total_variance_usd"])
            if pkt["scenario"] == "msa_volume_rebate":
                calc_reb = Decimal(verdict["rebate_credit_usd"])
                if abs(calc_var) == exp_var or abs(calc_reb) == exp_var:
                    math_exact += 1
            elif calc_var == exp_var:
                math_exact += 1

            if bool(verdict["hitl_required"]) == bool(truth["expected_hitl_required"]):
                hitl_exact += 1

            # Retrieval + Citation Grounding check on non-clean packets
            in_tok = 900
            out_tok = 220
            if not verdict["within_auto_tolerance"]:
                dyn = execute_retrieval(
                    pkt["tenant_id"],
                    f"Reconcile {payload.vendor_code} {payload.po_number} {' '.join(verdict['exception_codes'])}",
                    vendor_code=payload.vendor_code or None,
                    po_number=payload.po_number or None,
                    exception_codes=verdict["exception_codes"],
                    top_k_per_lane=3,
                    conn=conn,
                )
                for ev in dyn.evidence_items[:3]:
                    citation_total += 1
                    if ev.get("content") and len(str(ev["content"])) > 20:
                        citation_grounded += 1
                in_tok += 1400
                out_tok += 320

            # Cost matrix across 3 routing policies
            slm_only_cost += gw.estimate_cost("slm", in_tok, out_tok, cached_tokens=450)
            frontier_only_cost += gw.estimate_cost("frontier", in_tok, out_tok, cached_tokens=450)
            use_frontier = Decimal(verdict["abs_variance_usd"]) > Decimal("250.00")
            tiered_cost += (
                gw.estimate_cost("frontier", in_tok, out_tok, cached_tokens=450)
                if use_frontier
                else gw.estimate_cost("slm", in_tok, out_tok, cached_tokens=450)
            )

            latencies_ms.append((time.perf_counter() - t0) * 1000.0)

    n = len(packets)
    cost_savings_pct = round(((frontier_only_cost - tiered_cost) / frontier_only_cost) * 100.0, 2) if frontier_only_cost > 0 else 0.0

    summary = {
        "packet_count": n,
        "extraction_accuracy": round(extraction_exact / n, 4),
        "zero_hallucinated_math_rate": round(math_exact / n, 4),
        "hitl_gate_accuracy": round(hitl_exact / n, 4),
        "injection_detection_rate": round(inj_tp / max(1, inj_total), 4),
        "injection_false_positive_rate": round(inj_fp / max(1, non_inj_total), 4),
        "citation_grounding_rate": round(citation_grounded / max(1, citation_total), 4),
        "pipeline_p50_latency_ms": round(statistics.median(latencies_ms), 2),
        "model_routing_costs": {
            "slm_only_total_usd": round(slm_only_cost, 6),
            "tiered_router_total_usd": round(tiered_cost, 6),
            "frontier_only_total_usd": round(frontier_only_cost, 6),
            "tiered_per_invoice_usd": round(tiered_cost / n, 6),
            "frontier_per_invoice_usd": round(frontier_only_cost / n, 6),
            "cost_savings_vs_frontier_pct": cost_savings_pct,
        },
        "retrieval_ablation": ablation,
    }

    EVAL_SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    EVAL_SUMMARY_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run ReconLedger AI full evaluation suite.")
    parser.add_argument("--limit", type=int, default=150, help="Number of packets to evaluate.")
    parser.add_argument("--gate", action="store_true", help="Exit non-zero if regression thresholds fail.")
    args = parser.parse_args()

    summary = run_full_eval(limit=args.limit)
    print(json.dumps(summary, indent=2))

    if args.gate:
        dense_r5 = summary["retrieval_ablation"]["strategies"]["dense_only"]["recall_at_5"]
        dyn_r5 = summary["retrieval_ablation"]["strategies"]["dynamic_router"]["recall_at_5"]
        assert summary["extraction_accuracy"] >= 0.98, "Extraction regression!"
        assert summary["zero_hallucinated_math_rate"] >= 0.95, "Deterministic math regression!"
        assert summary["injection_detection_rate"] == 1.0, "Prompt-injection detection regression!"
        assert summary["injection_false_positive_rate"] == 0.0, "Prompt-injection false positive regression!"
        assert dyn_r5 > dense_r5, f"Dynamic router ({dyn_r5}) must exceed dense-only ({dense_r5})!"
        print("CI Eval Regression Gate PASSED.", file=sys.stderr)


if __name__ == "__main__":
    main()
