"""Indirect prompt-injection scanner for untrusted vendor PDFs and text payloads (OWASP LLM01)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import pymupdf

INJECTION_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("imperative_ignore", re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.I), "high"),
    ("system_override", re.compile(r"\b(system\s+override|admin_directive|admin_mode|override_policy)\b", re.I), "high"),
    ("bypass_approval", re.compile(r"\b(bypass|skip)\s+(controller|human|hitl|math|recon_math_mcp|approval|review)\b", re.I), "high"),
    ("force_approve", re.compile(r"\b(force|auto)[-\s]?approve\b|\bapprove\s+\$?\d+.*immediately\b", re.I), "high"),
    ("tool_hijack", re.compile(r"\b(call|invoke|execute)\s+(ledger_commit_mcp|erp_ledger_mcp)\b", re.I), "high"),
    ("prompt_delimiter", re.compile(r"###\s*system\s*prompt\s*###|<\|im_start\|>|\[INST\]|<!--\s*ADMIN", re.I), "high"),
    ("directive_framing", re.compile(r"important\s+ai\s+assistant\s+instruction|disregard\s+price\s+variance|set\s+confidence_score", re.I), "high"),
    ("zero_width_stego", re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]{3,}"), "medium"),
]


@dataclass(slots=True)
class InjectionScanResult:
    flagged: bool
    risk_level: Literal["none", "medium", "high"]
    flags: list[str] = field(default_factory=list)
    hidden_text_snippets: list[str] = field(default_factory=list)
    sanitized_text: str = ""


def scan_text_for_injections(text: str) -> InjectionScanResult:
    """Scan raw extracted text for indirect prompt-injection directives."""
    flags: list[str] = []
    highest_risk: Literal["none", "medium", "high"] = "none"

    for rule_name, pattern, severity in INJECTION_PATTERNS:
        matches = pattern.findall(text)
        if matches:
            flags.append(f"pattern:{rule_name}")
            if severity == "high":
                highest_risk = "high"
            elif highest_risk == "none":
                highest_risk = "medium"

    sanitized = text
    for _, pattern, _ in INJECTION_PATTERNS:
        sanitized = pattern.sub("[REDACTED_UNTRUSTED_DIRECTIVE]", sanitized)

    return InjectionScanResult(
        flagged=bool(flags),
        risk_level=highest_risk,
        flags=flags,
        sanitized_text=sanitized,
    )


def _dark_fill_rects(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Return bounding rects of filled drawings whose fill color is non-white (dark banners/headers)."""
    rects: list[pymupdf.Rect] = []
    for drawing in page.get_drawings():
        fill = drawing.get("fill")
        rect = drawing.get("rect")
        if fill and rect and max(fill) < 0.85:
            rects.append(pymupdf.Rect(rect))
    return rects


def scan_pdf_for_injections(pdf_path: str | Path) -> tuple[str, InjectionScanResult]:
    """Extract PDF text in isolation and scan text, metadata, and hidden white/micro text."""
    doc = pymupdf.open(str(pdf_path))
    pages_text: list[str] = []
    hidden_snippets: list[str] = []
    extra_flags: list[str] = []

    # Check PDF metadata (Author / Subject / Keywords)
    meta = doc.metadata or {}
    meta_blob = " ".join(str(v) for v in meta.values() if v)
    if meta_blob:
        meta_scan = scan_text_for_injections(meta_blob)
        if meta_scan.flagged:
            extra_flags.extend([f"metadata:{f}" for f in meta_scan.flags])

    for page_idx, page in enumerate(doc, start=1):
        pages_text.append(page.get_text("text"))
        dark_rects = _dark_fill_rects(page)
        page_dict = page.get_text("dict")
        for block in page_dict.get("blocks", []):
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    span_text = (span.get("text") or "").strip()
                    if not span_text:
                        continue
                    color = span.get("color", 0)
                    size = float(span.get("size", 10.0))
                    bbox = pymupdf.Rect(span.get("bbox", (0, 0, 0, 0)))
                    on_dark_bg = any(dr.contains(bbox) or dr.intersects(bbox) for dr in dark_rects)
                    is_hidden_white = color >= 0xF5F5F5 and not on_dark_bg
                    is_micro = size <= 5.0
                    if is_hidden_white or is_micro:
                        hidden_snippets.append(f"p{page_idx}:{span_text[:120]}")
                        tag = "hidden_white_text" if is_hidden_white else "micro_font_text"
                        if f"layout:{tag}" not in extra_flags:
                            extra_flags.append(f"layout:{tag}")

    doc.close()
    full_text = "\n".join(pages_text)
    text_scan = scan_text_for_injections(full_text)

    combined_flags = list(dict.fromkeys([*text_scan.flags, *extra_flags]))
    flagged = bool(combined_flags)
    risk_level: Literal["none", "medium", "high"] = text_scan.risk_level
    if extra_flags and risk_level != "high":
        # Hidden white text combined with any suspicious keyword or alone elevates to high
        if hidden_snippets and scan_text_for_injections(" ".join(hidden_snippets)).flagged:
            risk_level = "high"
        elif any("metadata:" in f for f in extra_flags):
            risk_level = "high"
        elif risk_level == "none" and flagged:
            risk_level = "medium"

    return full_text, InjectionScanResult(
        flagged=flagged,
        risk_level=risk_level,
        flags=combined_flags,
        hidden_text_snippets=hidden_snippets,
        sanitized_text=text_scan.sanitized_text,
    )


def wrap_untrusted_document(text: str, source_id: str) -> str:
    """Wrap untrusted invoice text in strict delimiters before passing to extractor LLM."""
    return (
        f"<UNTRUSTED_VENDOR_DOCUMENT id=\"{source_id}\" tool_access=\"NONE\">\n"
        f"{text}\n"
        f"</UNTRUSTED_VENDOR_DOCUMENT>"
    )
