"""Notification service: subscriptions, in-app inbox, and email delivery.

It publishes no events. It consumes UserRegistered, PostPublished and CommentAccepted.
"""
import logging
import uuid
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, Query, Response
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import errors
import events
from db import get_db, init_db
from errors import ApiError
from handlers import handle_event
from models import Notification, Preference, Subscription
from schemas import (
    NotificationOut,
    NotificationPage,
    Preferences,
    SubscriptionIn,
    SubscriptionList,
    SubscriptionOut,
    UnreadCount,
)
from security import User, current_user

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("notification")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    events.start_consumer(
        "notification-service", ["UserRegistered", "PostPublished", "CommentAccepted"], handle_event
    )
    yield


app = FastAPI(
    title="blog-notification",
    description="Inbox, subscriptions and notification preferences.",
    docs_url="/api/notifications/docs",
    redoc_url=None,
    openapi_url="/api/notifications/openapi.json",
    lifespan=lifespan,
)
errors.install(app)


def to_out(n: Notification) -> NotificationOut:
    return NotificationOut(
        id=str(n.id), type=n.type, message=n.message, link=n.link, read=n.read, created_at=n.created_at
    )


def to_sub(s: Subscription) -> SubscriptionOut:
    return SubscriptionOut(
        id=str(s.id), target_type=s.target_type, target_id=s.target_id, created_at=s.created_at
    )


def parse_uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise ApiError(404, "NOT_FOUND", f"{what} not found")


def health():
    return {"status": "ok", "service": "notification"}


app.add_api_route("/healthz", health, methods=["GET"], include_in_schema=False)
app.add_api_route("/api/notifications/healthz", health, methods=["GET"], include_in_schema=False)


# ---- inbox ------------------------------------------------------------------
@app.get("/api/notifications", response_model=NotificationPage)
def inbox(
    unread: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    stmt = select(Notification).where(Notification.user_id == user.id)
    if unread:
        stmt = stmt.where(Notification.read.is_(False))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(
        stmt.order_by(Notification.created_at.desc()).limit(page_size).offset((page - 1) * page_size)
    ).all()
    return NotificationPage(items=[to_out(n) for n in rows], page=page, page_size=page_size, total=total)


@app.get("/api/notifications/unread-count", response_model=UnreadCount)
def unread_count(user: User = Depends(current_user), db: Session = Depends(get_db)):
    n = db.scalar(
        select(func.count()).select_from(Notification).where(
            Notification.user_id == user.id, Notification.read.is_(False)
        )
    )
    return UnreadCount(unread=n)


@app.post("/api/notifications/read-all", status_code=204)
def read_all(user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read.is_(False))
        .values(read=True)
    )
    db.commit()
    return Response(status_code=204)


# ---- subscriptions ----------------------------------------------------------
@app.get("/api/notifications/subscriptions", response_model=SubscriptionList)
def list_subscriptions(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(Subscription).where(Subscription.user_id == user.id).order_by(Subscription.created_at)
    ).all()
    return SubscriptionList(items=[to_sub(s) for s in rows])


@app.post("/api/notifications/subscriptions", response_model=SubscriptionOut, status_code=201)
def create_subscription(
    payload: SubscriptionIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    target = payload.target_id.strip()
    if payload.target_type == "category":
        target = target.lower()
        if len(target) > 32:
            raise ApiError(422, "VALIDATION_ERROR", "category must be at most 32 characters",
                           [{"field": "target_id", "issue": "too long"}])
    if not target:
        raise ApiError(422, "VALIDATION_ERROR", "target_id is required",
                       [{"field": "target_id", "issue": "required"}])
    exists = db.scalar(
        select(Subscription.id).where(
            Subscription.user_id == user.id,
            Subscription.target_type == payload.target_type,
            Subscription.target_id == target,
        )
    )
    if exists:
        raise ApiError(409, "CONFLICT", "Already subscribed")
    sub = Subscription(user_id=user.id, target_type=payload.target_type, target_id=target)
    db.add(sub)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApiError(409, "CONFLICT", "Already subscribed")
    return to_sub(sub)


@app.delete("/api/notifications/subscriptions/{sub_id}", status_code=204)
def delete_subscription(sub_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    sub = db.get(Subscription, parse_uuid(sub_id, "Subscription"))
    if sub is None or sub.user_id != user.id:
        raise ApiError(404, "NOT_FOUND", "Subscription not found")
    db.delete(sub)
    db.commit()
    return Response(status_code=204)


# ---- preferences ------------------------------------------------------------
@app.get("/api/notifications/preferences", response_model=Preferences)
def get_preferences(user: User = Depends(current_user), db: Session = Depends(get_db)):
    pref = db.get(Preference, user.id)
    if pref is None:
        return Preferences()
    return Preferences(
        email_enabled=pref.email_enabled,
        notify_new_comments=pref.notify_new_comments,
        notify_replies=pref.notify_replies,
    )


@app.put("/api/notifications/preferences", response_model=Preferences)
def put_preferences(payload: Preferences, user: User = Depends(current_user), db: Session = Depends(get_db)):
    pref = db.get(Preference, user.id)
    if pref is None:
        pref = Preference(user_id=user.id)
        db.add(pref)
    pref.email_enabled = payload.email_enabled
    pref.notify_new_comments = payload.notify_new_comments
    pref.notify_replies = payload.notify_replies
    db.commit()
    return payload


# ---- single notification (declared last: /{id}/read) ------------------------
@app.post("/api/notifications/{notification_id}/read", status_code=204)
def mark_read(notification_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    n = db.get(Notification, parse_uuid(notification_id, "Notification"))
    if n is None or n.user_id != user.id:
        raise ApiError(404, "NOT_FOUND", "Notification not found")
    n.read = True
    db.commit()
    return Response(status_code=204)


@app.get("/", include_in_schema=False)
def index():
    return {"service": "notification", "docs": "/api/notifications/docs"}
