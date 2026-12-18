import psycopg
import pytest

from packages.db.config import get_settings
from packages.retrieval.hybrid import bm25_search, hybrid_contextual_search
from packages.retrieval.pageindex_nav import navigate_msa_tree
from packages.retrieval.router import execute_retrieval
from packages.retrieval.sql_lane import sql_bm25_lookup

TENANT_ID = "tenant-acme-corp"


def _db_available() -> bool:
    try:
        with psycopg.connect(get_settings().database_sync_url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM msa_trees LIMIT 1")
                return cur.fetchone() is not None
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _db_available(), reason="Seeded ParadeDB not running")


def test_paradedb_bm25_and_hybrid_search():
    with psycopg.connect(get_settings().database_sync_url) as conn:
        bm25_rows = bm25_search(conn, tenant_id=TENANT_ID, query="6100-FREIGHT fuel surcharge waiver")
        assert len(bm25_rows) >= 1
        hyb = hybrid_contextual_search(TENANT_ID, "How were partial damaged shipments coded?", top_k=3, conn=conn)
        assert len(hyb["results"]) >= 1
        assert any(r["section_id"] in ("AP-2.3", "CASE-2026-029") for r in hyb["results"])


def test_pageindex_navigation_pulls_intact_msa_section():
    res = navigate_msa_tree(
        TENANT_ID,
        "Does Acme waive fuel surcharge above $15,000?",
        vendor_code="VND-ACME",
        exception_codes=["UNAPPROVED_FREIGHT_SURCHARGE"],
        top_k=2,
    )
    assert len(res["results"]) >= 1
    top = res["results"][0]
    assert top["section_id"] == "3.2"
    assert top["page_start"] == 3 and top["page_end"] == 4
    assert "WAIVES 100%" in top["content"]


def test_dynamic_router_compound_query_and_sql_lane():
    sql_res = sql_bm25_lookup(TENANT_ID, "Lookup PO-2026-1001", po_number="PO-2026-1001")
    assert len(sql_res["results"]) >= 1
    assert sql_res["latency_ms"] < 250.0

    dyn = execute_retrieval(
        TENANT_ID,
        "Verify PO-2026-1001 freight surcharge waiver and historical precedent",
        vendor_code="VND-ACME",
        po_number="PO-2026-1001",
        exception_codes=["UNAPPROVED_FREIGHT_SURCHARGE"],
    )
    assert set(dyn.plan) == {"sql", "pageindex", "hybrid"}
    assert any(e["section_id"] == "3.2" for e in dyn.evidence_items)
