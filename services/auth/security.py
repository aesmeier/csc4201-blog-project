"""Auth verifies its own tokens with its in-process public key (no HTTP call to itself)."""
from dataclasses import dataclass
from typing import Optional

import jwt
from fastapi import Depends, Header

import keys
from errors import ApiError

ROLE_LEVEL = {"commenter": 1, "poster": 2, "admin": 3}


@dataclass
class Caller:
    id: str
    username: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def optional_user(authorization: Optional[str] = Header(default=None)) -> Optional[Caller]:
    if not authorization:
        return None
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise ApiError(401, "INVALID_TOKEN", "Authorization header must be 'Bearer <token>'")
    try:
        claims = keys.verify(parts[1])
    except jwt.PyJWTError:
        raise ApiError(401, "INVALID_TOKEN", "Invalid or expired token")
    if claims.get("role") not in ROLE_LEVEL:
        raise ApiError(401, "INVALID_TOKEN", "Token has no valid role")
    return Caller(id=str(claims["sub"]), username=str(claims.get("username", "")), role=claims["role"])


def current_user(user: Optional[Caller] = Depends(optional_user)) -> Caller:
    if user is None:
        raise ApiError(401, "UNAUTHORIZED", "Authentication required")
    return user


def require_role(minimum: str):
    def dependency(user: Caller = Depends(current_user)) -> Caller:
        if ROLE_LEVEL[user.role] < ROLE_LEVEL[minimum]:
            raise ApiError(403, "FORBIDDEN", f"Requires role '{minimum}' or higher")
        return user

    return dependency
