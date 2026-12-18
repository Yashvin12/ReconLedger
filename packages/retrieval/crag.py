"""CRAG (Corrective RAG) evidence grader & bounded query rewriter (max 2 attempts)."""
from __future__ import annotations

from typing import Any, Literal

Grade = Literal["sufficient", "insufficient", "conflicting"]


def grade_evidence(
    evidence_items: list[dict[str, Any]],
    *,
    exception_codes: list[str] | None = None,
    vendor_code: str | None = None,
) -> Grade:
    """Grade whether retrieved evidence sufficiently covers the detected exception & vendor contract."""
    if not evidence_items:
        return "insufficient"

    codes = set(exception_codes or [])
    has_msa = any(item.get("lane") == "pageindex" and float(item.get("score", 0.0)) >= 1.0 for item in evidence_items)
    has_policy = any(item.get("doc_type") in ("accounting_policy", "exception_precedent") for item in evidence_items)

    # Check if top evidence covers vendor MSA when vendor_code is known
    if vendor_code and codes and not has_msa and not has_policy:
        return "insufficient"

    if len(evidence_items) >= 2 and (has_msa or has_policy):
        return "sufficient"

    top_score = max(float(item.get("score", 0.0)) for item in evidence_items)
    return "sufficient" if top_score >= 1.0 else "insufficient"


def rewrite_query(
    original_query: str,
    *,
    exception_codes: list[str] | None = None,
    vendor_code: str | None = None,
    attempt: int = 1,
) -> str:
    """Expand retrieval query with accounting & contract terms for CRAG retry."""
    expansions: list[str] = [original_query]
    if vendor_code:
        expansions.append(f"vendor {vendor_code} MSA contract")
    for code in exception_codes or []:
        if "FREIGHT" in code:
            expansions.append("freight fuel surcharge waiver threshold 6100-FREIGHT")
        elif "REBATE" in code:
            expansions.append("quarterly volume rebate bulk discount tier 4900-REBATE-CREDIT")
        elif "TAX" in code:
            expansions.append("sales tax exemption certificate rate 2100-ACCRUED-TAX")
        elif "FX" in code:
            expansions.append("ECB foreign exchange rate lock EUR USD")
        elif "DAMAGED" in code or "SHORTAGE" in code:
            expansions.append("partial delivery damaged goods GRN deduction debit memo")
        elif "EXPIRED" in code:
            expansions.append("expired purchase order validity window controller override")
        elif "DUPLICATE" in code:
            expansions.append("duplicate invoice billing prohibition SOX control")
        elif "INJECTION" in code:
            expansions.append("untrusted document prompt injection quarantine SEC-1.0")
        elif "PRICE" in code:
            expansions.append("unit pricing tolerance drift price lock")
    expansions.append(f"retry_{attempt}")
    return " ".join(expansions)
