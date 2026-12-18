"""Short-lived server-signed approval tokens bound to (thread_id, invoice_hash, actor_role='controller')."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import dataclass

from packages.db.config import get_settings


class ApprovalTokenError(PermissionError):
    """Raised when an approval token is invalid, expired, forged, or mismatched."""


@dataclass(frozen=True)
class VerifiedApprovalToken:
    jti: str
    thread_id: str
    invoice_hash: str
    actor_id: str
    actor_role: str
    decision: str
    exp: int


def compute_invoice_hash(tenant_id: str, invoice_bytes_or_payload: bytes | str) -> str:
    """Deterministic SHA-256 hash binding an invoice payload/PDF to a tenant."""
    raw = (
        invoice_bytes_or_payload
        if isinstance(invoice_bytes_or_payload, bytes)
        else invoice_bytes_or_payload.encode("utf-8")
    )
    return hashlib.sha256(tenant_id.encode("utf-8") + b":" + raw).hexdigest()


def _b64_encode(data: bytes) -> str:
    return urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return urlsafe_b64decode(data + padding)


def issue_approval_token(
    *,
    thread_id: str,
    invoice_hash: str,
    actor_id: str,
    actor_role: str,
    decision: str = "approved",
    ttl_seconds: int = 300,
    secret: str | None = None,
) -> str:
    """Mint a short-lived HMAC-SHA256 approval token. Only 'controller' role may issue commit tokens."""
    if actor_role != "controller":
        raise ApprovalTokenError(
            f"Only 'controller' role may issue SOX ledger approval tokens (got '{actor_role}')."
        )
    if decision not in ("approved", "edited_approved"):
        raise ApprovalTokenError(f"Unsupported commit decision '{decision}'.")

    signing_secret = (secret or get_settings().approval_hmac_secret).encode("utf-8")
    now = int(time.time())
    payload = {
        "jti": str(uuid.uuid4()),
        "thread_id": thread_id,
        "invoice_hash": invoice_hash,
        "actor_id": actor_id,
        "actor_role": actor_role,
        "decision": decision,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    body_b64 = _b64_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = hmac.new(signing_secret, body_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{body_b64}.{_b64_encode(sig)}"


def verify_approval_token(
    token: str,
    *,
    expected_thread_id: str,
    expected_invoice_hash: str,
    secret: str | None = None,
    now_ts: int | None = None,
) -> VerifiedApprovalToken:
    """Verify HMAC signature, TTL, controller role, and exact binding to thread_id & invoice_hash."""
    if not token or "." not in token:
        raise ApprovalTokenError("Malformed or missing approval token.")

    try:
        body_b64, sig_b64 = token.split(".", 1)
        signing_secret = (secret or get_settings().approval_hmac_secret).encode("utf-8")
        expected_sig = hmac.new(signing_secret, body_b64.encode("ascii"), hashlib.sha256).digest()
        provided_sig = _b64_decode(sig_b64)
    except Exception as exc:
        raise ApprovalTokenError("Failed to decode approval token.") from exc

    if not hmac.compare_digest(expected_sig, provided_sig):
        raise ApprovalTokenError("Approval token HMAC signature verification failed.")

    payload = json.loads(_b64_decode(body_b64).decode("utf-8"))
    now = now_ts if now_ts is not None else int(time.time())
    if int(payload.get("exp", 0)) < now:
        raise ApprovalTokenError("Approval token has expired.")

    if payload.get("actor_role") != "controller":
        raise ApprovalTokenError("Approval token requires actor_role='controller'.")
    if payload.get("thread_id") != expected_thread_id:
        raise ApprovalTokenError("Approval token thread_id mismatch.")
    if payload.get("invoice_hash") != expected_invoice_hash:
        raise ApprovalTokenError("Approval token invoice_hash mismatch.")

    return VerifiedApprovalToken(
        jti=payload["jti"],
        thread_id=payload["thread_id"],
        invoice_hash=payload["invoice_hash"],
        actor_id=payload["actor_id"],
        actor_role=payload["actor_role"],
        decision=payload["decision"],
        exp=int(payload["exp"]),
    )
