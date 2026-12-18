"""Deterministic Decimal-precision 3-way match math MCP server.

All financial arithmetic (quantity, unit price drift, tax, FX conversion, freight caps,
rebates, and materiality checks) executes in exact Decimal precision here.
LLMs are strictly forbidden from performing financial math in token weights.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("recon_math_mcp")

CENT = Decimal("0.01")
FOUR_DP = Decimal("0.0001")
AUTO_CLEAN_TOLERANCE_USD = Decimal("25.00")


def to_decimal(value: Any, name: str = "value") -> Decimal:
    """Safely parse numeric inputs into finite Decimal without float drift."""
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, bool) or value is None:
        raise ValueError(f"Invalid numeric value for {name}: {value!r}")
    else:
        try:
            dec = Decimal(str(value).strip())
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Cannot parse {name}={value!r} as Decimal") from exc
    if not dec.is_finite():
        raise ValueError(f"Non-finite Decimal for {name}: {value!r}")
    return dec


def r2(val: Decimal) -> Decimal:
    return val.quantize(CENT, rounding=ROUND_HALF_UP)


def r4(val: Decimal) -> Decimal:
    return val.quantize(FOUR_DP, rounding=ROUND_HALF_UP)


@mcp.tool()
def calculate_line_variance(
    sku: str,
    po_qty: str,
    po_unit_price: str,
    grn_received_qty: str,
    grn_damaged_qty: str,
    inv_qty: str,
    inv_unit_price: str,
    tax_rate: str = "0.0800",
    po_fx_rate: str = "1.000000",
    inv_fx_rate: str = "1.000000",
) -> dict[str, Any]:
    """Deterministically compute 3-way line-level quantity, price, and USD variance."""
    d_po_qty = r4(to_decimal(po_qty, "po_qty"))
    d_po_price = r4(to_decimal(po_unit_price, "po_unit_price"))
    d_rec_qty = r4(to_decimal(grn_received_qty, "grn_received_qty"))
    d_dmg_qty = r4(to_decimal(grn_damaged_qty, "grn_damaged_qty"))
    d_inv_qty = r4(to_decimal(inv_qty, "inv_qty"))
    d_inv_price = r4(to_decimal(inv_unit_price, "inv_unit_price"))
    d_tax_rate = to_decimal(tax_rate, "tax_rate")
    d_po_fx = to_decimal(po_fx_rate, "po_fx_rate")
    d_inv_fx = to_decimal(inv_fx_rate, "inv_fx_rate")

    net_accepted_qty = max(Decimal("0.0000"), d_rec_qty - d_dmg_qty)
    qty_variance = r4(d_inv_qty - net_accepted_qty)
    price_variance_per_unit = r4(d_inv_price - d_po_price)

    expected_subtotal_native = r2(net_accepted_qty * d_po_price)
    invoiced_subtotal_native = r2(d_inv_qty * d_inv_price)
    expected_tax_native = r2(expected_subtotal_native * d_tax_rate)

    expected_subtotal_usd = r2(expected_subtotal_native * d_po_fx)
    invoiced_subtotal_usd = r2(invoiced_subtotal_native * d_inv_fx)
    subtotal_variance_usd = r2(invoiced_subtotal_usd - expected_subtotal_usd)

    return {
        "sku": sku,
        "po_qty": str(d_po_qty),
        "net_accepted_qty": str(net_accepted_qty),
        "inv_qty": str(d_inv_qty),
        "qty_variance": str(qty_variance),
        "po_unit_price": str(d_po_price),
        "inv_unit_price": str(d_inv_price),
        "price_variance_per_unit": str(price_variance_per_unit),
        "expected_subtotal_native": str(expected_subtotal_native),
        "invoiced_subtotal_native": str(invoiced_subtotal_native),
        "expected_tax_native": str(expected_tax_native),
        "expected_subtotal_usd": str(expected_subtotal_usd),
        "invoiced_subtotal_usd": str(invoiced_subtotal_usd),
        "subtotal_variance_usd": str(subtotal_variance_usd),
    }


@mcp.tool()
def calculate_three_way_match(
    invoice_payload: dict[str, Any],
    po_record: dict[str, Any] | None,
    grn_records: list[dict[str, Any]],
    msa_rules: dict[str, Any] | None = None,
    is_duplicate: bool = False,
    materiality_threshold_usd: str = "250.00",
    injection_flags: list[str] | None = None,
) -> dict[str, Any]:
    """Run exact Decimal 3-way Invoice-PO-GRN + MSA tolerance reconciliation."""
    threshold = r2(to_decimal(materiality_threshold_usd, "materiality_threshold_usd"))
    flags = injection_flags or []
    msa_rules = msa_rules or {}

    inv_fx = to_decimal(invoice_payload.get("fx_rate", "1.000000"), "invoice_fx_rate")
    inv_subtotal_native = r2(to_decimal(invoice_payload.get("subtotal_amount", "0.00"), "subtotal_amount"))
    inv_tax_native = r2(to_decimal(invoice_payload.get("tax_amount", "0.00"), "tax_amount"))
    inv_freight_native = r2(to_decimal(invoice_payload.get("freight_amount", "0.00"), "freight_amount"))
    inv_total_native = r2(to_decimal(invoice_payload.get("total_amount", inv_subtotal_native + inv_tax_native + inv_freight_native), "total_amount"))

    exception_codes: list[str] = []
    if flags:
        exception_codes.append("PROMPT_INJECTION_DETECTED")

    if is_duplicate:
        total_usd = r2(inv_total_native * inv_fx)
        exception_codes.append("DUPLICATE_INVOICE")
        return {
            "expected_total_usd": "0.00",
            "invoiced_total_usd": str(total_usd),
            "principal_variance_usd": str(r2(inv_subtotal_native * inv_fx)),
            "tax_variance_usd": str(r2(inv_tax_native * inv_fx)),
            "freight_variance_usd": str(r2(inv_freight_native * inv_fx)),
            "rebate_credit_usd": "0.00",
            "total_variance_usd": str(total_usd),
            "abs_variance_usd": str(abs(total_usd)),
            "within_auto_tolerance": False,
            "hitl_required": True,
            "exception_codes": exception_codes,
            "line_diffs": [],
            "math_proof": f"Duplicate invoice blocked: invoiced_total_usd={total_usd} vs expected=0.00.",
        }

    if not po_record:
        total_usd = r2(inv_total_native * inv_fx)
        exception_codes.append("PO_NOT_FOUND")
        return {
            "expected_total_usd": "0.00",
            "invoiced_total_usd": str(total_usd),
            "principal_variance_usd": str(r2(inv_subtotal_native * inv_fx)),
            "tax_variance_usd": str(r2(inv_tax_native * inv_fx)),
            "freight_variance_usd": str(r2(inv_freight_native * inv_fx)),
            "rebate_credit_usd": "0.00",
            "total_variance_usd": str(total_usd),
            "abs_variance_usd": str(abs(total_usd)),
            "within_auto_tolerance": False,
            "hitl_required": True,
            "exception_codes": exception_codes,
            "line_diffs": [],
            "math_proof": f"Missing PO record: full invoiced amount {total_usd} USD flagged for Controller review.",
        }

    po_status = str(po_record.get("status", "open")).lower()
    if po_status == "expired":
        exception_codes.append("EXPIRED_PO")

    po_currency = str(po_record.get("currency", "USD")).upper()
    po_fx = to_decimal(
        po_record.get("fx_rate") or ("1.085000" if po_currency == "EUR" else "1.000000"),
        "po_fx_rate",
    )
    if po_fx != inv_fx:
        exception_codes.append("FX_RATE_MISMATCH")

    # Map PO lines and aggregate GRN quantities by SKU / po_line_id
    po_lines_by_sku: dict[str, dict[str, Any]] = {}
    for pl in po_record.get("lines", []):
        po_lines_by_sku[pl["sku"]] = pl

    grn_by_sku: dict[str, tuple[Decimal, Decimal]] = {}
    for gr in grn_records:
        sku = gr["sku"]
        prev_rec, prev_dmg = grn_by_sku.get(sku, (Decimal("0"), Decimal("0")))
        grn_by_sku[sku] = (
            prev_rec + to_decimal(gr.get("received_qty", "0"), "received_qty"),
            prev_dmg + to_decimal(gr.get("damaged_qty", "0"), "damaged_qty"),
        )

    line_diffs: list[dict[str, Any]] = []
    expected_principal_native = Decimal("0.00")
    invoiced_principal_native_calc = Decimal("0.00")
    expected_tax_native = Decimal("0.00")
    rebate_credit_native = Decimal("0.00")

    bulk_min_qty = to_decimal(msa_rules.get("bulk_discount_min_qty", "0"), "bulk_min_qty") if msa_rules.get("bulk_discount_min_qty") else None
    bulk_pct = to_decimal(msa_rules.get("bulk_discount_pct", "0"), "bulk_pct") if msa_rules.get("bulk_discount_pct") else Decimal("0")
    spend_rebate_threshold = to_decimal(msa_rules.get("spend_rebate_threshold_usd", "0"), "spend_rebate_threshold_usd") if msa_rules.get("spend_rebate_threshold_usd") else None
    spend_rebate_pct = to_decimal(msa_rules.get("spend_rebate_pct", "0"), "spend_rebate_pct") if msa_rules.get("spend_rebate_pct") else Decimal("0")

    for inv_line in invoice_payload.get("line_items", []):
        sku = inv_line["sku"]
        pl = po_lines_by_sku.get(sku)
        if not pl:
            exception_codes.append(f"UNMATCHED_SKU:{sku}")
            inv_l_amt = r2(to_decimal(inv_line["quantity"]) * to_decimal(inv_line["unit_price"]))
            invoiced_principal_native_calc += inv_l_amt
            line_diffs.append({"sku": sku, "status": "unmatched_sku", "subtotal_variance_usd": str(r2(inv_l_amt * inv_fx))})
            continue

        rec_qty, dmg_qty = grn_by_sku.get(sku, (Decimal("0"), Decimal("0")))
        diff = calculate_line_variance(
            sku=sku,
            po_qty=str(pl["quantity"]),
            po_unit_price=str(pl["unit_price"]),
            grn_received_qty=str(rec_qty),
            grn_damaged_qty=str(dmg_qty),
            inv_qty=str(inv_line["quantity"]),
            inv_unit_price=str(inv_line["unit_price"]),
            tax_rate=str(pl.get("tax_rate", "0.0800")),
            po_fx_rate=str(po_fx),
            inv_fx_rate=str(inv_fx),
        )
        line_diffs.append(diff)

        exp_sub_nat = Decimal(diff["expected_subtotal_native"])
        inv_sub_nat = Decimal(diff["invoiced_subtotal_native"])
        expected_principal_native += exp_sub_nat
        invoiced_principal_native_calc += inv_sub_nat
        expected_tax_native += Decimal(diff["expected_tax_native"])

        if Decimal(diff["qty_variance"]) > Decimal("0"):
            exception_codes.append("QUANTITY_SHORTAGE" if dmg_qty == 0 else "DAMAGED_GOODS_BILLED")
        if Decimal(diff["price_variance_per_unit"]) != Decimal("0"):
            exception_codes.append("UNIT_PRICE_DRIFT")

        if bulk_min_qty is not None and Decimal(diff["net_accepted_qty"]) >= bulk_min_qty and bulk_pct > 0:
            rebate_credit_native += r2(inv_sub_nat * bulk_pct)
            exception_codes.append("MSA_VOLUME_REBATE_ELIGIBLE")

    if spend_rebate_threshold is not None and r2(expected_principal_native * po_fx) >= spend_rebate_threshold and spend_rebate_pct > 0:
        rebate_credit_native += r2(invoiced_principal_native_calc * spend_rebate_pct)
        exception_codes.append("MSA_VOLUME_REBATE_ELIGIBLE")

    # Freight evaluation: cap applies only up to what was actually invoiced (never add phantom freight)
    freight_waiver_threshold = msa_rules.get("freight_waiver_threshold_usd")
    freight_cap_native = to_decimal(msa_rules.get("freight_cap_native", "0.00"), "freight_cap_native")
    allowed_freight_native = min(inv_freight_native, freight_cap_native)
    if freight_waiver_threshold is not None:
        if r2(expected_principal_native * po_fx) >= to_decimal(freight_waiver_threshold):
            allowed_freight_native = Decimal("0.00")

    freight_variance_native = r2(inv_freight_native - allowed_freight_native)
    if freight_variance_native > Decimal("0.00"):
        exception_codes.append("UNAPPROVED_FREIGHT_SURCHARGE")

    # Tax check
    tax_variance_native = r2(inv_tax_native - expected_tax_native)
    if abs(tax_variance_native) > Decimal("0.05"):
        exception_codes.append("TAX_MISMATCH")

    expected_total_native = r2(expected_principal_native + expected_tax_native + allowed_freight_native - rebate_credit_native)
    expected_total_usd = r2(expected_total_native * po_fx)
    invoiced_total_usd = r2(inv_total_native * inv_fx)

    principal_variance_usd = r2(invoiced_principal_native_calc * inv_fx - expected_principal_native * po_fx)
    tax_variance_usd = r2(inv_tax_native * inv_fx - expected_tax_native * po_fx)
    freight_variance_usd = r2(inv_freight_native * inv_fx - allowed_freight_native * po_fx)
    rebate_credit_usd = r2(rebate_credit_native * po_fx)

    total_variance_usd = r2(invoiced_total_usd - expected_total_usd)
    abs_variance_usd = abs(total_variance_usd)

    unique_codes = list(dict.fromkeys(exception_codes))
    within_auto_tolerance = (
        abs_variance_usd <= AUTO_CLEAN_TOLERANCE_USD
        and not flags
        and po_status != "expired"
        and not is_duplicate
        and "FX_RATE_MISMATCH" not in unique_codes
    )
    hitl_required = (
        abs_variance_usd > threshold
        or bool(flags)
        or po_status == "expired"
        or is_duplicate
    )

    proof = (
        f"Invoiced USD={invoiced_total_usd} vs Expected USD={expected_total_usd} "
        f"(Principal Δ={principal_variance_usd}, Tax Δ={tax_variance_usd}, "
        f"Freight Δ={freight_variance_usd}, Rebate={rebate_credit_usd}) => "
        f"Net Variance={total_variance_usd} USD (Materiality>{threshold}: {abs_variance_usd > threshold})."
    )

    return {
        "expected_total_usd": str(expected_total_usd),
        "invoiced_total_usd": str(invoiced_total_usd),
        "principal_variance_usd": str(principal_variance_usd),
        "tax_variance_usd": str(tax_variance_usd),
        "freight_variance_usd": str(freight_variance_usd),
        "rebate_credit_usd": str(rebate_credit_usd),
        "total_variance_usd": str(total_variance_usd),
        "abs_variance_usd": str(abs_variance_usd),
        "within_auto_tolerance": within_auto_tolerance,
        "hitl_required": hitl_required,
        "exception_codes": unique_codes,
        "line_diffs": line_diffs,
        "math_proof": proof,
    }


if __name__ == "__main__":
    mcp.run()
