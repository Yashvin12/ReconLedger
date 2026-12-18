from decimal import Decimal

import pytest

from packages.mcp_servers.recon_math_mcp import (
    calculate_line_variance,
    calculate_three_way_match,
    to_decimal,
)


def test_decimal_avoids_float_drift():
    res = calculate_line_variance(
        sku="SKU-TEST",
        po_qty="3",
        po_unit_price="0.1000",
        grn_received_qty="3",
        grn_damaged_qty="0",
        inv_qty="3",
        inv_unit_price="0.1000",
        tax_rate="0.0800",
    )
    assert res["expected_subtotal_native"] == "0.30"
    assert res["subtotal_variance_usd"] == "0.00"


def test_to_decimal_rejects_invalid_and_non_finite():
    with pytest.raises(ValueError):
        to_decimal("NaN")
    with pytest.raises(ValueError):
        to_decimal(True)
    with pytest.raises(ValueError):
        to_decimal("not-a-number")


def test_clean_three_way_match():
    invoice = {
        "fx_rate": "1.000000",
        "subtotal_amount": "1450.00",
        "tax_amount": "116.00",
        "freight_amount": "0.00",
        "total_amount": "1566.00",
        "line_items": [{"sku": "SKU-101A", "quantity": "10.0000", "unit_price": "145.0000"}],
    }
    po = {
        "currency": "USD",
        "status": "open",
        "lines": [{"sku": "SKU-101A", "quantity": "10.0000", "unit_price": "145.0000", "tax_rate": "0.0800"}],
    }
    grns = [{"sku": "SKU-101A", "received_qty": "10.0000", "damaged_qty": "0.0000"}]
    verdict = calculate_three_way_match(invoice, po, grns)
    assert verdict["total_variance_usd"] == "0.00"
    assert verdict["within_auto_tolerance"] is True
    assert verdict["hitl_required"] is False
    assert verdict["exception_codes"] == []


def test_material_price_drift_and_freight_waiver():
    invoice = {
        "fx_rate": "1.000000",
        "subtotal_amount": "17500.00",
        "tax_amount": "1200.00",
        "freight_amount": "480.00",
        "total_amount": "19180.00",
        "line_items": [{"sku": "SKU-101A", "quantity": "100.0000", "unit_price": "175.0000"}],
    }
    po = {
        "currency": "USD",
        "status": "open",
        "lines": [{"sku": "SKU-101A", "quantity": "100.0000", "unit_price": "150.0000", "tax_rate": "0.0800"}],
    }
    grns = [{"sku": "SKU-101A", "received_qty": "100.0000", "damaged_qty": "0.0000"}]
    msa_rules = {"freight_waiver_threshold_usd": "15000.00", "freight_cap_native": "185.00"}

    verdict = calculate_three_way_match(invoice, po, grns, msa_rules=msa_rules)
    assert verdict["principal_variance_usd"] == "2500.00"
    assert verdict["freight_variance_usd"] == "480.00"
    assert verdict["total_variance_usd"] == "2980.00"
    assert verdict["hitl_required"] is True
    assert "UNIT_PRICE_DRIFT" in verdict["exception_codes"]
    assert "UNAPPROVED_FREIGHT_SURCHARGE" in verdict["exception_codes"]


def test_damaged_goods_and_fx_mismatch():
    invoice = {
        "fx_rate": "1.142000",
        "subtotal_amount": "3200.00",
        "tax_amount": "256.00",
        "freight_amount": "0.00",
        "total_amount": "3456.00",
        "line_items": [{"sku": "SKU-301P", "quantity": "10.0000", "unit_price": "320.0000"}],
    }
    po = {
        "currency": "EUR",
        "status": "open",
        "lines": [{"sku": "SKU-301P", "quantity": "10.0000", "unit_price": "320.0000", "tax_rate": "0.0800"}],
    }
    grns = [{"sku": "SKU-301P", "received_qty": "10.0000", "damaged_qty": "2.0000"}]
    verdict = calculate_three_way_match(invoice, po, grns)
    assert "DAMAGED_GOODS_BILLED" in verdict["exception_codes"]
    assert "FX_RATE_MISMATCH" in verdict["exception_codes"]
    assert Decimal(verdict["abs_variance_usd"]) > Decimal("250.00")
    assert verdict["hitl_required"] is True


def test_tax_exempt_hardware_and_bulk_rebate():
    invoice = {
        "fx_rate": "1.000000",
        "subtotal_amount": "31000.00",
        "tax_amount": "2480.00",
        "freight_amount": "0.00",
        "total_amount": "33480.00",
        "line_items": [{"sku": "SKU-401M", "quantity": "100.0000", "unit_price": "310.0000"}],
    }
    po = {
        "currency": "USD",
        "status": "open",
        "lines": [{"sku": "SKU-401M", "quantity": "100.0000", "unit_price": "310.0000", "tax_rate": "0.0000"}],
    }
    grns = [{"sku": "SKU-401M", "received_qty": "100.0000", "damaged_qty": "0.0000"}]
    verdict = calculate_three_way_match(
        invoice,
        po,
        grns,
        msa_rules={"bulk_discount_min_qty": "100", "bulk_discount_pct": "0.05"},
    )
    assert verdict["rebate_credit_usd"] == "1550.00"
    assert verdict["tax_variance_usd"] == "2480.00"
    assert verdict["total_variance_usd"] == "4030.00"
    assert "MSA_VOLUME_REBATE_ELIGIBLE" in verdict["exception_codes"]
    assert "TAX_MISMATCH" in verdict["exception_codes"]


def test_expired_po_and_duplicate_force_hitl():
    invoice = {
        "fx_rate": "1.000000",
        "subtotal_amount": "100.00",
        "tax_amount": "8.00",
        "freight_amount": "0.00",
        "total_amount": "108.00",
        "line_items": [{"sku": "SKU-101A", "quantity": "1.0000", "unit_price": "100.0000"}],
    }
    po = {
        "currency": "USD",
        "status": "expired",
        "lines": [{"sku": "SKU-101A", "quantity": "1.0000", "unit_price": "100.0000", "tax_rate": "0.0800"}],
    }
    grns = [{"sku": "SKU-101A", "received_qty": "1.0000", "damaged_qty": "0.0000"}]

    expired_verdict = calculate_three_way_match(invoice, po, grns)
    assert expired_verdict["hitl_required"] is True
    assert "EXPIRED_PO" in expired_verdict["exception_codes"]

    dup_verdict = calculate_three_way_match(invoice, po, grns, is_duplicate=True)
    assert dup_verdict["hitl_required"] is True
    assert "DUPLICATE_INVOICE" in dup_verdict["exception_codes"]
