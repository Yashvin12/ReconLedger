"""Tenant-isolated Redis policy cache (OWASP LLM02).

Strictly enforces `cache:{tenant_id}:policy:{hash}` naming and blocks caching
invoice-specific PII, PO numbers, or variance verdicts.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

_FORBIDDEN_FIELDS = {
    "invoice_number",
    "invoice_id",
    "variance_usd",
    "tax_id",
    "bank_account",
    "iban",
    "vendor_code",
    "po_number",
    "hitl_decision",
}

_INVOICE_ID_PATTERN = re.compile(r"\b(?:INV|PO|GRN)-\d{4,}", re.I)


class CacheIsolationError(ValueError):
    """Raised when attempting to cache forbidden invoice/PII data or un-scoped keys."""


class TenantPolicyCache:
    def __init__(self, redis_client: Any | None = None) -> None:
        self._redis = redis_client
        self._memory: dict[str, str] = {}

    @staticmethod
    def build_key(tenant_id: str, policy_query: str) -> str:
        if not tenant_id or ":" in tenant_id:
            raise CacheIsolationError("Invalid tenant_id for cache key isolation.")
        if _INVOICE_ID_PATTERN.search(policy_query):
            raise CacheIsolationError(
                "Policy cache rejects invoice/PO-specific queries to prevent cross-tenant/PII leakage."
            )
        digest = hashlib.sha256(policy_query.strip().lower().encode("utf-8")).hexdigest()[:24]
        return f"cache:{tenant_id}:policy:{digest}"

    @staticmethod
    def validate_payload(payload: dict[str, Any]) -> None:
        overlap = _FORBIDDEN_FIELDS.intersection({k.lower() for k in payload.keys()})
        if overlap:
            raise CacheIsolationError(
                f"Forbidden invoice/PII fields cannot enter policy cache: {sorted(overlap)}"
            )

    async def get(self, tenant_id: str, policy_query: str) -> dict[str, Any] | None:
        key = self.build_key(tenant_id, policy_query)
        raw = await self._redis.get(key) if self._redis is not None else self._memory.get(key)
        if not raw:
            return None
        return json.loads(raw)

    async def set(
        self,
        tenant_id: str,
        policy_query: str,
        payload: dict[str, Any],
        ttl_seconds: int = 3600,
    ) -> str:
        self.validate_payload(payload)
        key = self.build_key(tenant_id, policy_query)
        encoded = json.dumps(payload, sort_keys=True)
        if self._redis is not None:
            await self._redis.set(key, encoded, ex=ttl_seconds)
        else:
            self._memory[key] = encoded
        return key
