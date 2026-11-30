"""Auth service: accounts, passwords, roles, and JWT issuing.

Other services never call this service per request. They verify RS256 tokens with the public
key published at /api/auth/.well-known/jwks.json.
"""
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Optional

import bcrypt
from fastapi import Depends, FastAPI, Query, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import errors
import events
import keys
from db import SessionLocal, get_db, init_db
from errors import ApiError
from models import User
from schemas import (
    LoginIn,
    LoginOut,
    LoginUser,
    PublicUser,
    RegisterIn,
    RoleIn,
    UserOut,
    UserPage,
    user_out,
)
from security import Caller, current_user, require_role

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("auth")

TOKEN_TTL_SECONDS = 3600
# A real hash to compare against when the username is unknown, so timing doesn't reveal it.
_DUMMY_HASH = bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt()).decode()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def check_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


def registered_event(u: User) -> dict:
    return {"user_id": str(u.id), "username": u.username, "email": u.email}


def seed_users() -> None:
    """Create the first admin (and optional demo accounts) so there is someone to log in as."""
    wanted = []
    admin_pw = os.getenv("ADMIN_PASSWORD")
    if admin_pw:
        wanted.append(("admin", "admin@blog.local", admin_pw, "admin"))
    if os.getenv("SEED_DEMO_USERS", "false").lower() == "true":
        demo_pw = os.getenv("DEMO_PASSWORD", "demo-password-1")
        wanted += [
            ("alice", "alice@blog.local", demo_pw, "poster"),
            ("bob", "bob@blog.local", demo_pw, "commenter"),
        ]
    with SessionLocal() as db:
        for username, email, password, role in wanted:
            user = db.scalar(select(User).where(User.username_lower == username))
            if user is None:
                user = User(
                    username=username, username_lower=username, email=email,
                    email_lower=email, password_hash=hash_password(password), role=role,
                )
                db.add(user)
                db.commit()
                log.info("seeded %s (%s)", username, role)
            # Re-announce so Notification learns the address even if it started later.
            events.publish_safe("UserRegistered", registered_event(user))


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    seed_users()
    yield


app = FastAPI(
    title="blog-auth",
    description="Accounts, roles and tokens.",
    docs_url="/api/auth/docs",
    redoc_url=None,
    openapi_url="/api/auth/openapi.json",
    lifespan=lifespan,
)
errors.install(app)


def parse_uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise ApiError(404, "NOT_FOUND", "User not found")


def get_user_or_404(db: Session, user_id: str) -> User:
    user = db.get(User, parse_uuid(user_id))
    if user is None:
        raise ApiError(404, "NOT_FOUND", "User not found")
    return user


def health():
    return {"status": "ok", "service": "auth"}


app.add_api_route("/healthz", health, methods=["GET"], include_in_schema=False)
app.add_api_route("/api/auth/healthz", health, methods=["GET"], include_in_schema=False)


@app.get("/api/auth/.well-known/jwks.json")
def jwks():
    return keys.jwks()


@app.post("/api/auth/register", response_model=UserOut, status_code=201)
def register(payload: RegisterIn, db: Session = Depends(get_db)):
    if db.scalar(select(User.id).where(User.username_lower == payload.username.lower())):
        raise ApiError(409, "CONFLICT", "Username is already taken", [{"field": "username", "issue": "taken"}])
    if db.scalar(select(User.id).where(User.email_lower == payload.email.lower())):
        raise ApiError(409, "CONFLICT", "Email is already registered", [{"field": "email", "issue": "taken"}])
    user = User(
        username=payload.username,
        username_lower=payload.username.lower(),
        email=payload.email,
        email_lower=payload.email.lower(),
        password_hash=hash_password(payload.password),
        role="commenter",
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # lost a race with a concurrent registration
        db.rollback()
        raise ApiError(409, "CONFLICT", "Username or email is already registered")
    events.publish_safe("UserRegistered", registered_event(user))
    return user_out(user)


@app.post("/api/auth/login", response_model=LoginOut)
def login(payload: LoginIn, db: Session = Depends(get_db)):
    name = payload.username.strip().lower()
    column = User.email_lower if "@" in name else User.username_lower
    user = db.scalar(select(User).where(column == name))
    ok = check_password(payload.password, user.password_hash if user else _DUMMY_HASH)
    if user is None or not ok:
        raise ApiError(401, "INVALID_CREDENTIALS", "Wrong username or password")
    now = int(time.time())
    token = keys.sign(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": user.role,
            "iat": now,
            "exp": now + TOKEN_TTL_SECONDS,
        }
    )
    return LoginOut(
        access_token=token,
        expires_in=TOKEN_TTL_SECONDS,
        user=LoginUser(id=str(user.id), username=user.username, role=user.role),
    )


@app.get("/api/auth/me", response_model=UserOut)
def me(caller: Caller = Depends(current_user), db: Session = Depends(get_db)):
    return user_out(get_user_or_404(db, caller.id))


@app.get("/api/auth/users", response_model=UserPage)
def list_users(
    role: Optional[str] = Query(default=None, pattern="^(commenter|poster|admin)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    caller: Caller = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    stmt = select(User)
    if role:
        stmt = stmt.where(User.role == role)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(
        stmt.order_by(User.created_at.asc()).limit(page_size).offset((page - 1) * page_size)
    ).all()
    return UserPage(items=[user_out(u) for u in rows], page=page, page_size=page_size, total=total)


@app.get("/api/auth/users/{user_id}", response_model=PublicUser)
def public_profile(user_id: str, db: Session = Depends(get_db)):
    u = get_user_or_404(db, user_id)
    return PublicUser(id=str(u.id), username=u.username, role=u.role)


@app.patch("/api/auth/users/{user_id}/role", response_model=UserOut)
def change_role(
    user_id: str,
    payload: RoleIn,
    caller: Caller = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    user = get_user_or_404(db, user_id)
    if str(user.id) == caller.id and payload.role != "admin":
        raise ApiError(409, "CONFLICT", "Admins cannot demote themselves")
    user.role = payload.role  # takes effect in tokens issued from now on
    db.commit()
    return user_out(user)


@app.delete("/api/auth/users/{user_id}", status_code=204)
def delete_user(
    user_id: str,
    caller: Caller = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    user = get_user_or_404(db, user_id)
    if str(user.id) == caller.id:
        raise ApiError(409, "CONFLICT", "Admins cannot delete themselves")
    db.delete(user)
    db.commit()
    return Response(status_code=204)


@app.get("/", include_in_schema=False)
def index():
    return {"service": "auth", "docs": "/api/auth/docs"}
