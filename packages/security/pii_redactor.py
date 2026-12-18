"""PII and sensitive financial identifier redaction prior to telemetry/LLM export."""
from __future__ import annotations

import re
from typing import Any

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:US-EIN-|EIN[:\s#]*)?\d{2}-\d{7}\b", re.I), "[REDACTED_TAX_ID]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED_SSN]"),
    (re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,28}\b"), "[REDACTED_IBAN]"),
    (re.compile(r"\b(?:ACCT|ACCOUNT|ROUTING|ABA)[:\s#-]*\d{6,17}\b", re.I), "[REDACTED_BANK_ACCT]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
]


def redact_pii(text: str) -> str:
    """Mask tax IDs, SSNs, IBANs, bank account numbers, and emails."""
    out = text
    for pattern, replacement in _PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def redact_dict(payload: Any) -> Any:
    """Recursively redact PII strings inside JSON-like dictionaries and lists."""
    if isinstance(payload, str):
        return redact_pii(payload)
    if isinstance(payload, list):
        return [redact_dict(item) for item in payload]
    if isinstance(payload, dict):
        sensitive_keys = {"tax_id", "bank_account", "routing_number", "iban", "ssn"}
        cleaned: dict[str, Any] = {}
        for k, v in payload.items():
            if k.lower() in sensitive_keys and isinstance(v, str):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = redact_dict(v)
        return cleaned
    return payload
