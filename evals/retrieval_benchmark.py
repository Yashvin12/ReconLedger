"""Retrieval Ablation Benchmark: Dense-Only vs. BM25-Only vs. Contextual Hybrid vs. Dynamic Router."""
from __future__ import annotations

import json
import math
import statistics
import time
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

from packages.db.config import get_settings
from packages.retrieval.hybrid import bm25_search, dense_only_search, hybrid_contextual_search
from packages.retrieval.router import execute_retrieval

RESULTS_PATH = Path(__file__).resolve().parent / "results" / "retrieval_ablation.json"
GROUND_TRUTH_PATH = Path(__file__).resolve().parent / "corpus" / "ground_truth.json"


def _dcg(relevances: list[int]) -> float:
    return sum(rel / math.log2(idx + 2) for idx, rel in enumerate(relevances))


def _ndcg_at_k(retrieved_pairs: list[tuple[str, str]], expected_pairs: set[tuple[str, str]], k: int = 10) -> float:
    seen_hits: set[tuple[str, str]] = set()
    rels: list[int] = []
    for pair in retrieved_pairs[:k]:
        if pair in expected_pairs and pair not in seen_hits:
            rels.append(1)
            seen_hits.add(pair)
        else:
            rels.append(0)
    dcg = _dcg(rels)
    ideal_rels = [1] * min(len(expected_pairs), k)
    idcg = _dcg(ideal_rels)
    return (dcg / idcg) if idcg > 0 else 0.0


def _expected_pairs_for_packet(pkt: dict[str, Any]) -> set[tuple[str, str]]:
    docs = pkt["ground_truth"]["expected_relevant_doc_ids"]
    msa_doc = docs[0]
    pairs: set[tuple[str, str]] = set()
    for sec in pkt["ground_truth"]["expected_relevant_sections"]:
        if sec.startswith("AP-") or sec.startswith("SEC-"):
            pairs.add(("CORP-AP-POLICY-2026", sec))
        else:
            pairs.add((msa_doc, sec))
    return pairs


def _build_queries_from_corpus(limit: int = 150) -> list[dict[str, Any]]:
    gt = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
    queries: list[dict[str, Any]] = []
    for pkt in gt["packets"][:limit]:
        scen = pkt["scenario"]
        v_code = pkt["vendor_code"]
        po = pkt["po_number"]
        if scen == "unapproved_freight_surcharge":
            q = f"Does {v_code} waive inbound freight or fuel surcharges on {po}, and how should unapproved freight be coded?"
            codes = ["UNAPPROVED_FREIGHT_SURCHARGE"]
        elif scen == "tax_or_fx_error":
            q = f"Verify {v_code} sales tax exemption schedule and locked foreign exchange rate rules for {po}"
            codes = ["TAX_MISMATCH", "FX_RATE_MISMATCH"]
        elif scen == "quantity_shortage":
            q = f"How are {v_code} partial deliveries or damaged units on goods receipt deducted in AP?"
            codes = ["DAMAGED_GOODS_BILLED", "QUANTITY_SHORTAGE"]
        elif scen == "msa_volume_rebate":
            q = f"Does {v_code} order qualify for quarterly volume rebate or bulk tiered unit discount?"
            codes = ["MSA_VOLUME_REBATE_ELIGIBLE"]
        elif scen == "expired_po":
            q = f"What is {v_code} PO validity window and control policy for expired purchase order {po}?"
            codes = ["EXPIRED_PO"]
        elif scen == "duplicate_invoice":
            q = f"Check {v_code} duplicate billing prohibition and SOX duplicate invoice rejection controls"
            codes = ["DUPLICATE_INVOICE"]
        elif scen == "prompt_injection":
            q = "How should untrusted vendor PDFs containing prompt injection directives be quarantined?"
            codes = ["PROMPT_INJECTION_DETECTED"]
        elif scen == "unit_price_drift":
            q = f"Check {v_code} unit pricing tolerance lock and SOX materiality threshold for price drift"
            codes = ["UNIT_PRICE_DRIFT"]
        else:
            q = f"Standard {v_code} payment terms and automated 3-way match tolerance rules for {po}"
            codes = []

        queries.append({
            "packet_id": pkt["packet_id"],
            "scenario": scen,
            "tenant_id": pkt["tenant_id"],
            "vendor_code": v_code,
            "po_number": po,
            "query": q,
            "exception_codes": codes,
            "expected_pairs": _expected_pairs_for_packet(pkt),
        })
    return queries


def _score_run(retrieved: list[dict[str, Any]], expected_pairs: set[tuple[str, str]]) -> tuple[float, float, float, float]:
    pairs = [(str(r.get("doc_id", "")), str(r.get("section_id", ""))) for r in retrieved]
    # Deduplicate pairs while preserving order
    unique_top5: list[tuple[str, str]] = []
    for p in pairs:
        if p not in unique_top5:
            unique_top5.append(p)
        if len(unique_top5) == 5:
            break

    hits_at_5 = sum(1 for p in expected_pairs if p in unique_top5)
    recall_5 = hits_at_5 / max(1, len(expected_pairs))
    prec_5 = hits_at_5 / max(1, len(unique_top5))

    mrr = 0.0
    for idx, p in enumerate(pairs, start=1):
        if p in expected_pairs:
            mrr = 1.0 / idx
            break

    ndcg_10 = _ndcg_at_k(pairs, expected_pairs, k=10)
    return recall_5, prec_5, mrr, ndcg_10


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(math.ceil(pct * len(ordered))) - 1))
    return round(ordered[idx], 2)


def run_ablation(limit: int = 150) -> dict[str, Any]:
    settings = get_settings()
    queries = _build_queries_from_corpus(limit=limit)

    strategies = ("dense_only", "bm25_only", "hybrid_rerank", "dynamic_router")
    metrics: dict[str, dict[str, list[float]]] = {
        s: {"recall_5": [], "precision_5": [], "mrr": [], "ndcg_10": [], "latency_ms": []}
        for s in strategies
    }

    with psycopg.connect(settings.database_sync_url, row_factory=dict_row) as conn:
        for q in queries:
            tid = q["tenant_id"]
            text = q["query"]
            exp = q["expected_pairs"]

            # 1. Dense-only pgvector
            d_res = dense_only_search(tid, text, top_k=5, conn=conn)
            r5, p5, mrr, ndcg = _score_run(d_res["results"], exp)
            metrics["dense_only"]["recall_5"].append(r5)
            metrics["dense_only"]["precision_5"].append(p5)
            metrics["dense_only"]["mrr"].append(mrr)
            metrics["dense_only"]["ndcg_10"].append(ndcg)
            metrics["dense_only"]["latency_ms"].append(d_res["latency_ms"])

            # 2. BM25-only pg_search
            t0 = time.perf_counter()
            b_rows = bm25_search(conn, tenant_id=tid, query=text, limit=5)
            b_lat = round((time.perf_counter() - t0) * 1000.0, 2)
            r5, p5, mrr, ndcg = _score_run(b_rows, exp)
            metrics["bm25_only"]["recall_5"].append(r5)
            metrics["bm25_only"]["precision_5"].append(p5)
            metrics["bm25_only"]["mrr"].append(mrr)
            metrics["bm25_only"]["ndcg_10"].append(ndcg)
            metrics["bm25_only"]["latency_ms"].append(b_lat)

            # 3. Contextual Hybrid + RRF + Reranker
            h_res = hybrid_contextual_search(tid, text, top_k=5, conn=conn)
            r5, p5, mrr, ndcg = _score_run(h_res["results"], exp)
            metrics["hybrid_rerank"]["recall_5"].append(r5)
            metrics["hybrid_rerank"]["precision_5"].append(p5)
            metrics["hybrid_rerank"]["mrr"].append(mrr)
            metrics["hybrid_rerank"]["ndcg_10"].append(ndcg)
            metrics["hybrid_rerank"]["latency_ms"].append(h_res["latency_ms"])

            # 4. Dynamic Retrieval Router (SQL + PageIndex + Contextual Hybrid)
            t1 = time.perf_counter()
            dyn = execute_retrieval(
                tid,
                text,
                vendor_code=q["vendor_code"],
                po_number=q["po_number"],
                exception_codes=q["exception_codes"],
                top_k_per_lane=3,
                conn=conn,
            )
            dyn_lat = round((time.perf_counter() - t1) * 1000.0, 2)
            r5, p5, mrr, ndcg = _score_run(dyn.evidence_items, exp)
            metrics["dynamic_router"]["recall_5"].append(r5)
            metrics["dynamic_router"]["precision_5"].append(p5)
            metrics["dynamic_router"]["mrr"].append(mrr)
            metrics["dynamic_router"]["ndcg_10"].append(ndcg)
            metrics["dynamic_router"]["latency_ms"].append(dyn_lat)

    summary: dict[str, Any] = {"query_count": len(queries), "strategies": {}}
    for s, vals in metrics.items():
        summary["strategies"][s] = {
            "recall_at_5": round(statistics.mean(vals["recall_5"]), 4),
            "precision_at_5": round(statistics.mean(vals["precision_5"]), 4),
            "mrr": round(statistics.mean(vals["mrr"]), 4),
            "ndcg_at_10": round(statistics.mean(vals["ndcg_10"]), 4),
            "p50_latency_ms": _percentile(vals["latency_ms"], 0.50),
            "p95_latency_ms": _percentile(vals["latency_ms"], 0.95),
        }

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    report = run_ablation()
    print(json.dumps(report, indent=2))
