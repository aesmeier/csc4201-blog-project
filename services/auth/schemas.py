import re
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,32}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RegisterIn(BaseModel):
    username: str
    email: str
    password: str = Field(min_length=8)

    @field_validator("username")
    @classmethod
    def _username(cls, v):
        if not USERNAME_RE.match(v):
            raise ValueError("3-32 characters: letters, digits and underscore only")
        return v

    @field_validator("email")
    @classmethod
    def _email(cls, v):
        v = v.strip()
        if len(v) > 254 or not EMAIL_RE.match(v):
            raise ValueError("must be a valid email address")
        return v

    @field_validator("password")
    @classmethod
    def _password(cls, v):
        if len(v.encode()) > 72:
            raise ValueError("must be at most 72 bytes")
        return v


class LoginIn(BaseModel):
    username: str
    password: str


class RoleIn(BaseModel):
    role: str = Field(pattern="^(commenter|poster|admin)$")


class UserOut(BaseModel):
    id: str
    username: str
    email: str
    role: str
    created_at: datetime


class PublicUser(BaseModel):
    id: str
    username: str
    role: str


class LoginUser(BaseModel):
    id: str
    username: str
    role: str


class LoginOut(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    user: LoginUser


class UserPage(BaseModel):
    items: List[UserOut]
    page: int
    page_size: int
    total: int


def user_out(u) -> UserOut:
    return UserOut(id=str(u.id), username=u.username, email=u.email, role=u.role, created_at=u.created_at)
