"""Dynamic Multi-Strategy Retrieval Router across SQL+BM25, PageIndex Tree, and Contextual Hybrid."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

import psycopg

from packages.retrieval.hybrid import hybrid_contextual_search
from packages.retrieval.pageindex_nav import navigate_msa_tree
from packages.retrieval.sql_lane import sql_bm25_lookup

RetrievalLane = Literal["sql", "pageindex", "hybrid"]

_SQL_KEYWORDS = re.compile(r"\b(PO-\d+|GRN-\d+|SKU-[A-Z0-9]+|\d{4}-[A-Z-]+|lookup|unit_price)\b", re.I)
_MSA_KEYWORDS = re.compile(
    r"\b(msa|contract|clause|waiver|waive|freight|fuel|surcharge|rebate|volume|discount|exhibit|"
    r"tax.?exempt|fx|rate.?lock|payment.?terms|net\s+\d+|allowance|damaged|expired|duplicate)\b",
    re.I,
)
_POLICY_KEYWORDS = re.compile(
    r"\b(policy|gaap|sox|materiality|precedent|prior|historical|coded|treatment|quarantine|"
    r"injection|partial|shortage|memo|how\s+were|how\s+are|accounting|tolerance|3-way|match|auto-approval|rules)\b",
    re.I,
)


@dataclass
class RetrievalOutput:
    plan: list[RetrievalLane]
    evidence_items: list[dict[str, Any]]
    lane_latencies_ms: dict[str, float] = field(default_factory=dict)


def classify_retrieval_plan(
    query: str,
    *,
    exception_codes: list[str] | None = None,
    vendor_code: str | None = None,
) -> list[RetrievalLane]:
    """Classify query & variance codes into optimal retrieval execution lanes."""
    lanes: list[RetrievalLane] = []
    codes = set(exception_codes or [])

    if _SQL_KEYWORDS.search(query):
        lanes.append("sql")

    if "PROMPT_INJECTION_DETECTED" not in codes and (
        _MSA_KEYWORDS.search(query)
        or vendor_code
        or codes
        & {
            "UNAPPROVED_FREIGHT_SURCHARGE",
            "MSA_VOLUME_REBATE_ELIGIBLE",
            "TAX_MISMATCH",
            "FX_RATE_MISMATCH",
            "UNIT_PRICE_DRIFT",
            "EXPIRED_PO",
            "DAMAGED_GOODS_BILLED",
            "DUPLICATE_INVOICE",
        }
    ):
        lanes.append("pageindex")

    if _POLICY_KEYWORDS.search(query) or codes & {
        "QUANTITY_SHORTAGE",
        "DAMAGED_GOODS_BILLED",
        "UNAPPROVED_FREIGHT_SURCHARGE",
        "TAX_MISMATCH",
        "FX_RATE_MISMATCH",
        "PROMPT_INJECTION_DETECTED",
        "EXPIRED_PO",
        "DUPLICATE_INVOICE",
        "MSA_VOLUME_REBATE_ELIGIBLE",
        "UNIT_PRICE_DRIFT",
    }:
        lanes.append("hybrid")

    if not lanes:
        lanes = ["pageindex", "hybrid"]
    return lanes


def execute_retrieval(
    tenant_id: str,
    query: str,
    *,
    vendor_code: str | None = None,
    po_number: str | None = None,
    exception_codes: list[str] | None = None,
    top_k_per_lane: int = 3,
    conn: psycopg.Connection[Any] | None = None,
) -> RetrievalOutput:
    """Execute Dynamic Retrieval Router lanes and unify citations."""
    plan = classify_retrieval_plan(query, exception_codes=exception_codes, vendor_code=vendor_code)
    evidence: list[dict[str, Any]] = []
    latencies: dict[str, float] = {}

    if "sql" in plan:
        sql_res = sql_bm25_lookup(tenant_id, query, po_number=po_number, top_k=min(2, top_k_per_lane))
        latencies["sql"] = sql_res["latency_ms"]
        evidence.extend(sql_res["results"])

    if "pageindex" in plan:
        tree_res = navigate_msa_tree(
            tenant_id,
            query,
            vendor_code=vendor_code,
            exception_codes=exception_codes,
            top_k=top_k_per_lane,
            conn=conn,
        )
        latencies["pageindex"] = tree_res["latency_ms"]
        evidence.extend(tree_res["results"])

    if "hybrid" in plan:
        # When PageIndex handles MSA sections, focus Hybrid on accounting policies & precedents
        exclude_msa = "msa_clause" if "pageindex" in plan else None
        hyb_res = hybrid_contextual_search(
            tenant_id,
            query,
            exclude_doc_type=exclude_msa,
            top_k=top_k_per_lane,
            conn=conn,
        )
        latencies["hybrid"] = hyb_res["latency_ms"]
        evidence.extend(hyb_res["results"])

    # Deduplicate by (doc_id, section_id) keeping highest score while preserving lane attribution
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    for item in evidence:
        key = (str(item.get("doc_id", "")), str(item.get("section_id", "")))
        prev = seen.get(key)
        if prev is None or (item["lane"] == "pageindex" and prev["lane"] != "pageindex"):
            seen[key] = item

    # Calibrated cross-lane score scaling (bounded in [0, 1]) without inflating weak lane hits
    normalized: list[dict[str, Any]] = []
    for it in seen.values():
        norm_it = dict(it)
        raw_sc = float(it.get("score", 0.0))
        lane_name = it["lane"]
        if lane_name == "pageindex":
            cal = raw_sc / (raw_sc + 2.0)
        elif lane_name == "hybrid":
            cal = raw_sc / (raw_sc + 0.5)
        else:
            cal = 0.25
        norm_it["raw_score"] = raw_sc
        norm_it["score"] = round(cal, 4)
        normalized.append(norm_it)

    deduped = sorted(normalized, key=lambda x: float(x.get("score", 0.0)), reverse=True)
    return RetrievalOutput(plan=plan, evidence_items=deduped, lane_latencies_ms=latencies)
