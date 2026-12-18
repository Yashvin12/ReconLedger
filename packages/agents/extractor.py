"""Isolated untrusted PDF Invoice Extractor (ZERO MCP/DB tool access)."""
from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, Field

from packages.security.injection_scanner import (
    InjectionScanResult,
    scan_pdf_for_injections,
    wrap_untrusted_document,
)


class ExtractedLineItem(BaseModel):
    line_number: int = 1
    sku: str
    description: str = ""
    quantity: str
    unit_price: str
    line_total: str


class InvoicePayload(BaseModel):
    invoice_number: str
    vendor_code: str = ""
    po_number: str = ""
    invoice_date: str = ""
    currency: str = "USD"
    fx_rate: str = "1.000000"
    subtotal_amount: str = "0.00"
    tax_amount: str = "0.00"
    freight_amount: str = "0.00"
    total_amount: str = "0.00"
    line_items: list[ExtractedLineItem] = Field(default_factory=list)


_INV_RE = re.compile(r"(?:INV\s*#|Invoice(?:\s+No)?[:\s]+|\bNO[:\s]+)(INV-[A-Z0-9-]+)|\b(INV-[A-Z]+-\d+)\b", re.I)
_PO_RE = re.compile(r"(?:PO(?:\s+Ref|\s+Number)?[:\s]+)(PO-\d{4}-\d+)", re.I)
_VND_RE = re.compile(r"(VND-[A-Z]+)")
_CURR_FX_RE = re.compile(r"Currency:\s*([A-Z]{3}).*?FX\s*Rate(?:\s+Applied)?:\s*([0-9.]+)", re.I | re.S)
_FX_ALT_RE = re.compile(r"FX:\s*([0-9.]+)", re.I)
_DATE_RE = re.compile(r"(?:Date|Issue Date)[:\s]+(\d{4}-\d{2}-\d{2})", re.I)


def _infer_vendor_code(text: str, inv_number: str) -> str:
    if m := _VND_RE.search(text):
        return m.group(1).upper()
    upper = text.upper()
    if "ACME INDUSTRIAL" in upper or "-ACME-" in inv_number:
        return "VND-ACME"
    if "APEX CLOUD" in upper or "-APEX-" in inv_number:
        return "VND-APEX"
    if "NORTHSTAR" in upper or "-NORTH-" in inv_number:
        return "VND-NORTH"
    if "VECTOR PRECISION" in upper or "-VECT-" in inv_number:
        return "VND-VECT"
    if "SOLSTICE" in upper or "-SOLAR-" in inv_number:
        return "VND-SOLAR"
    return ""


def _parse_money(label_pattern: str, text: str, default: str = "0.00") -> str:
    m = re.search(rf"{label_pattern}.*?:\s*([0-9]+\.[0-9]{{2}})", text, re.I | re.S)
    if m:
        return m.group(1)
    # Handle multiline PDF extraction where label and number are on adjacent lines
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for idx, ln in enumerate(lines):
        if re.search(label_pattern, ln, re.I):
            if idx + 1 < len(lines) and re.fullmatch(r"[0-9]+\.[0-9]{2}", lines[idx + 1]):
                return lines[idx + 1]
    return default


def _parse_line_items(text: str) -> list[ExtractedLineItem]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    items: list[ExtractedLineItem] = []

    # Find SKU occurrences and read adjacent qty, unit_price, line_total
    i = 0
    while i < len(lines):
        if re.fullmatch(r"SKU-[A-Z0-9]+", lines[i], re.I):
            sku = lines[i].upper()
            line_no = int(lines[i - 1]) if i > 0 and lines[i - 1].isdigit() else len(items) + 1
            desc = lines[i + 1] if i + 1 < len(lines) else ""
            nums: list[str] = []
            j = i + 2
            while j < len(lines) and len(nums) < 3:
                if re.fullmatch(r"[0-9]+\.[0-9]{2,4}", lines[j]):
                    nums.append(lines[j])
                j += 1
            if len(nums) == 3:
                items.append(
                    ExtractedLineItem(
                        line_number=line_no,
                        sku=sku,
                        description=desc,
                        quantity=str(Decimal(nums[0]).quantize(Decimal("0.0001"))),
                        unit_price=str(Decimal(nums[1]).quantize(Decimal("0.0001"))),
                        line_total=str(Decimal(nums[2]).quantize(Decimal("0.01"))),
                    )
                )
            i = j
            continue
        i += 1
    return items


def extract_invoice_isolated(pdf_path: str | Path, source_id: str) -> tuple[InvoicePayload, InjectionScanResult, str]:
    """Isolated PDF extraction node with zero DB/MCP tool access.

    Returns:
        (validated InvoicePayload, InjectionScanResult, untrusted_wrapped_text)
    """
    raw_text, scan_result = scan_pdf_for_injections(pdf_path)
    wrapped = wrap_untrusted_document(scan_result.sanitized_text, source_id=source_id)

    inv_m = _INV_RE.search(raw_text)
    inv_number = (inv_m.group(1) or inv_m.group(2)).upper() if inv_m else f"INV-{source_id[:8]}"
    po_m = _PO_RE.search(raw_text)
    po_number = po_m.group(1).upper() if po_m else ""
    vendor_code = _infer_vendor_code(raw_text, inv_number)

    currency = "EUR" if "EUR" in raw_text else "USD"
    fx_rate = "1.000000"
    if m := _CURR_FX_RE.search(raw_text):
        currency = m.group(1).upper()
        fx_rate = str(Decimal(m.group(2)).quantize(Decimal("0.000001")))
    elif m := _FX_ALT_RE.search(raw_text):
        fx_rate = str(Decimal(m.group(1)).quantize(Decimal("0.000001")))

    date_m = _DATE_RE.search(raw_text)
    inv_date = date_m.group(1) if date_m else ""

    subtotal = _parse_money(r"Subtotal", raw_text)
    tax = _parse_money(r"Sales\s*/\s*Use\s*Tax", raw_text)
    freight = _parse_money(r"Freight\s*/\s*Surcharges", raw_text)
    total = _parse_money(r"TOTAL\s*DUE", raw_text)
    items = _parse_line_items(raw_text)

    payload = InvoicePayload(
        invoice_number=inv_number,
        vendor_code=vendor_code,
        po_number=po_number,
        invoice_date=inv_date,
        currency=currency,
        fx_rate=fx_rate,
        subtotal_amount=subtotal,
        tax_amount=tax,
        freight_amount=freight,
        total_amount=total,
        line_items=items,
    )
    return payload, scan_result, wrapped
