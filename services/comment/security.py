"""JWT validation. Tokens are issued by the Auth service.

AUTH_MODE=jwks (default): verify RS256 tokens using Auth's public keys.
AUTH_MODE=dev:            verify HS256 tokens signed with DEV_JWT_SECRET, so the
                          service can be used before the Auth service exists.
                          Mint test tokens with tools/make_token.py.
"""
import os
from dataclasses import dataclass
from typing import Optional

import jwt
from fastapi import Depends, Header

from errors import ApiError

AUTH_MODE = os.getenv("AUTH_MODE", "jwks")
AUTH_JWKS_URL = os.getenv("AUTH_JWKS_URL", "http://auth/api/auth/.well-known/jwks.json")
DEV_JWT_SECRET = os.getenv("DEV_JWT_SECRET", "dev-secret-change-me")

ROLE_LEVEL = {"commenter": 1, "poster": 2, "admin": 3}


@dataclass
class User:
    id: str
    username: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


_jwks_client: Optional[jwt.PyJWKClient] = None


def _client() -> jwt.PyJWKClient:
    global _jwks_client
    if _jwks_client is None:
        _jwks_client = jwt.PyJWKClient(AUTH_JWKS_URL, cache_keys=True, lifespan=3600)
    return _jwks_client


def decode_token(token: str) -> User:
    try:
        if AUTH_MODE == "dev":
            claims = jwt.decode(
                token, DEV_JWT_SECRET, algorithms=["HS256"], options={"require": ["exp", "sub"]}
            )
        else:
            key = _client().get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token, key, algorithms=["RS256"], options={"require": ["exp", "sub"]}
            )
    except jwt.PyJWKClientConnectionError:
        raise ApiError(503, "AUTH_UNAVAILABLE", "Could not reach the auth service to verify the token")
    except jwt.PyJWTError:
        raise ApiError(401, "INVALID_TOKEN", "Invalid or expired token")

    role = claims.get("role")
    if role not in ROLE_LEVEL:
        raise ApiError(401, "INVALID_TOKEN", "Token has no valid role")
    return User(id=str(claims["sub"]), username=str(claims.get("username", "")), role=role)


def optional_user(authorization: Optional[str] = Header(default=None)) -> Optional[User]:
    if not authorization:
        return None
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise ApiError(401, "INVALID_TOKEN", "Authorization header must be 'Bearer <token>'")
    return decode_token(parts[1])


def current_user(user: Optional[User] = Depends(optional_user)) -> User:
    if user is None:
        raise ApiError(401, "UNAUTHORIZED", "Authentication required")
    return user


def require_role(minimum: str):
    """Roles are cumulative: commenter < poster < admin."""

    def dependency(user: User = Depends(current_user)) -> User:
        if ROLE_LEVEL[user.role] < ROLE_LEVEL[minimum]:
            raise ApiError(403, "FORBIDDEN", f"Requires role '{minimum}' or higher")
        return user

    return dependency
