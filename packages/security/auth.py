"""JWT authentication and RBAC (analyst, controller, auditor) for ReconLedger AI."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

import jwt
from pydantic import BaseModel

from packages.db.config import get_settings

Role = Literal["analyst", "controller", "auditor"]


class AuthError(PermissionError):
    """Raised on invalid JWT or insufficient RBAC privileges."""


class AuthenticatedUser(BaseModel):
    user_id: str
    email: str
    tenant_id: str
    role: Role


def create_access_token(
    *,
    user_id: str,
    email: str,
    tenant_id: str,
    role: Role,
    expires_minutes: int | None = None,
    secret: str | None = None,
) -> str:
    settings = get_settings()
    exp_mins = expires_minutes or settings.jwt_expire_minutes
    now = datetime.now(UTC)
    payload = {
        "sub": user_id,
        "email": email,
        "tenant_id": tenant_id,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=exp_mins)).timestamp()),
    }
    return jwt.encode(payload, secret or settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str, secret: str | None = None) -> AuthenticatedUser:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            secret or settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
        )
        return AuthenticatedUser(
            user_id=payload["sub"],
            email=payload["email"],
            tenant_id=payload["tenant_id"],
            role=payload["role"],
        )
    except Exception as exc:
        raise AuthError(f"Invalid or expired JWT: {exc}") from exc


def assert_role(user: AuthenticatedUser, allowed_roles: tuple[Role, ...]) -> None:
    if user.role not in allowed_roles:
        raise AuthError(f"Role '{user.role}' is not authorized; requires one of {allowed_roles}.")
