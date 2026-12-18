from pathlib import Path

from packages.retrieval.crag import grade_evidence, rewrite_query
from packages.retrieval.hybrid import reciprocal_rank_fusion, rerank_candidates
from packages.retrieval.pageindex_nav import build_pageindex_tree_from_pdf, score_tree_node
from packages.retrieval.router import classify_retrieval_plan


def test_build_pageindex_tree_from_generated_msa_pdf():
    pdf_path = Path("evals/corpus/msas/MSA-VND-ACME-2026.pdf")
    tree = build_pageindex_tree_from_pdf(pdf_path, "MSA-VND-ACME-2026", "VND-ACME")
    assert tree["total_pages"] >= 1
    assert len(tree["nodes"]) == 4
    sec_ids = [n["section_id"] for n in tree["nodes"]]
    assert sec_ids == ["1.0", "2.1", "3.2", "4.2"]
    assert any(n["has_tables"] for n in tree["nodes"])


def test_pageindex_node_scoring_selects_freight_section():
    nodes = [
        {"section_id": "1.0", "title": "Scope & Payment Terms", "summary": "Net 30 days", "has_tables": False},
        {"section_id": "3.2", "title": "Freight & Fuel Surcharge Waiver Threshold", "summary": "Waives freight above $15,000", "has_tables": True},
        {"section_id": "4.2", "title": "Quarterly Volume Rebate Schedule", "summary": "3% rebate above $50k", "has_tables": True},
    ]
    scores = [(score_tree_node("Does vendor waive fuel surcharge above $15,000?", n), n["section_id"]) for n in nodes]
    scores.sort(reverse=True)
    assert scores[0][1] == "3.2"


def test_rrf_and_rerank_precision():
    bm25 = [
        {"id": "1", "title": "Freight Waiver", "section_id": "AP-3.1", "contextualized_text": "GL 6100-FREIGHT waiver policy"},
        {"id": "2", "title": "Tax Policy", "section_id": "AP-4.2", "contextualized_text": "sales tax"},
    ]
    vec = [
        {"id": "2", "title": "Tax Policy", "section_id": "AP-4.2", "contextualized_text": "sales tax"},
        {"id": "1", "title": "Freight Waiver", "section_id": "AP-3.1", "contextualized_text": "GL 6100-FREIGHT waiver policy"},
    ]
    fused = reciprocal_rank_fusion(bm25, vec, k=60)
    assert len(fused) == 2
    reranked = rerank_candidates("6100-FREIGHT waiver policy", fused, top_k=2)
    assert reranked[0]["id"] == "1"


def test_dynamic_router_lane_classification():
    assert classify_retrieval_plan("Lookup PO-2026-1001 and SKU-101A") == ["sql"]
    plan_msa = classify_retrieval_plan(
        "Does VND-ACME waive fuel surcharge?",
        exception_codes=["UNAPPROVED_FREIGHT_SURCHARGE"],
        vendor_code="VND-ACME",
    )
    assert "pageindex" in plan_msa
    assert "hybrid" in plan_msa

    plan_compound = classify_retrieval_plan(
        "Verify PO-2026-1001 SKU-101A freight waiver and historical precedent memo",
        exception_codes=["UNAPPROVED_FREIGHT_SURCHARGE"],
        vendor_code="VND-ACME",
    )
    assert set(plan_compound) == {"sql", "pageindex", "hybrid"}


def test_crag_grader_and_query_rewrite():
    assert grade_evidence([], exception_codes=["UNAPPROVED_FREIGHT_SURCHARGE"], vendor_code="VND-ACME") == "insufficient"
    sufficient = [
        {"lane": "pageindex", "score": 3.5, "doc_id": "MSA-VND-ACME-2026", "section_id": "3.2"},
        {"lane": "hybrid", "score": 1.4, "doc_type": "accounting_policy", "section_id": "AP-3.1"},
    ]
    assert grade_evidence(sufficient, exception_codes=["UNAPPROVED_FREIGHT_SURCHARGE"], vendor_code="VND-ACME") == "sufficient"
    rewritten = rewrite_query("freight fee", exception_codes=["UNAPPROVED_FREIGHT_SURCHARGE"], vendor_code="VND-ACME", attempt=1)
    assert "6100-FREIGHT" in rewritten
    assert "VND-ACME" in rewritten
