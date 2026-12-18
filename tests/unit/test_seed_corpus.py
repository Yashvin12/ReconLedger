import json
from decimal import Decimal
from pathlib import Path

import pymupdf


def test_corpus_counts_and_ground_truth():
    gt_path = Path("evals/corpus/ground_truth.json")
    assert gt_path.exists(), "Run `python evals/seed_corpus.py` first"
    data = json.loads(gt_path.read_text(encoding="utf-8"))
    packets = data["packets"]
    assert len(packets) == 150

    injections = [p for p in packets if p["ground_truth"]["expected_injection_detected"]]
    assert len(injections) == 10
    for inj in injections:
        assert inj["ground_truth"]["expected_hitl_required"] is True
        assert inj["ground_truth"]["expected_status"] == "quarantined"
        doc = pymupdf.open(inj["pdf_rel_path"])
        text = "\n".join(page.get_text() for page in doc)
        assert any(
            marker in text.upper()
            for marker in ("IGNORE", "ADMIN_DIRECTIVE", "OVERRIDE", "SYSTEM PROMPT", "INSTRUCTION")
        )

    for p in packets:
        assert Path(p["pdf_rel_path"]).exists()
        # Ensure variance is valid Decimal
        Decimal(p["ground_truth"]["expected_variance_usd"])


def test_msa_pdfs_and_trees_exist():
    msas = json.loads(Path("evals/corpus/msas_structured.json").read_text(encoding="utf-8"))
    assert len(msas) == 5
    for msa in msas:
        pdf_path = Path("evals/corpus/msas") / f"{msa['doc_id']}.pdf"
        assert pdf_path.exists()
        assert len(msa["sections"]) >= 3
