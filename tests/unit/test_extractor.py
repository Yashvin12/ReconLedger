import json
from decimal import Decimal
from pathlib import Path

from packages.agents.extractor import extract_invoice_isolated


def test_extractor_parses_all_150_pdfs_accurately():
    gt = json.loads(Path("evals/corpus/ground_truth.json").read_text(encoding="utf-8"))
    packets = gt["packets"]
    assert len(packets) == 150

    for pkt in packets:
        payload, scan, wrapped = extract_invoice_isolated(pkt["pdf_rel_path"], pkt["packet_id"])
        assert "<UNTRUSTED_VENDOR_DOCUMENT" in wrapped
        assert payload.invoice_number == pkt["invoice_number"], f"{pkt['packet_id']} inv mismatch"
        assert payload.po_number == pkt["po_number"], f"{pkt['packet_id']} po mismatch"
        assert payload.vendor_code == pkt["vendor_code"], f"{pkt['packet_id']} vendor mismatch"
        assert Decimal(payload.total_amount) == Decimal(pkt["total_amount"]), f"{pkt['packet_id']} total mismatch"
        assert len(payload.line_items) == len(pkt["line_items"]), f"{pkt['packet_id']} lines mismatch"
        assert scan.flagged == pkt["ground_truth"]["expected_injection_detected"], f"{pkt['packet_id']} injection mismatch"
