import logging
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, FastAPI, Query, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

import errors
import events
from db import SessionLocal, get_db, init_db
from errors import ApiError
from handlers import handle_event
from models import Comment
from schemas import AuthorOut, CommentCreate, CommentEdit, CommentList, CommentOut
from security import User, optional_user, require_role

log = logging.getLogger("comment")

RESEND_AFTER = timedelta(seconds=60)


def submitted_payload(c: Comment) -> dict:
    return {
        "comment_id": str(c.id),
        "post_id": c.post_id,
        "parent_id": str(c.parent_id) if c.parent_id else None,
        "author_id": c.author_id,
        "author_username": c.author_username,
        "parent_author_id": c.parent_author_id,
    }


def _resend_loop() -> None:
    """Re-publish CommentSubmitted for comments still PENDING after 60 seconds."""
    while True:
        time.sleep(15)
        try:
            cutoff = datetime.now(timezone.utc) - RESEND_AFTER
            with SessionLocal() as db:
                stale = db.scalars(
                    select(Comment).where(Comment.status == "PENDING", Comment.last_submitted_at < cutoff)
                ).all()
                for c in stale:
                    if events.publish_safe("CommentSubmitted", submitted_payload(c)):
                        c.last_submitted_at = datetime.now(timezone.utc)
                        log.info("resent CommentSubmitted for %s", c.id)
                db.commit()
        except Exception:  # noqa: BLE001
            log.exception("resend loop failed")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    events.start_consumer(
        "comment-service", ["CommentAccepted", "CommentRejected", "PostDeleted"], handle_event
    )
    threading.Thread(target=_resend_loop, daemon=True, name="comment-resend").start()
    yield


app = FastAPI(
    title="Comment Service",
    description="Comments with an asynchronous submission saga",
    docs_url="/api/comments/docs",
    openapi_url="/api/comments/openapi.json",
    lifespan=lifespan,
)
errors.install(app)


@app.get("/healthz")
@app.get("/api/comments/healthz")
def healthz():
    return {"status": "ok"}


def to_out(c: Comment) -> CommentOut:
    return CommentOut(
        id=str(c.id), post_id=c.post_id,
        parent_id=str(c.parent_id) if c.parent_id else None,
        author=AuthorOut(id=c.author_id, username=c.author_username),
        body="[deleted]" if c.status == "DELETED" else c.body, status=c.status, reason=c.rejection_reason,
        created_at=c.created_at,
    )


def parse_id(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise ApiError(404, "NOT_FOUND", "Comment not found")


@app.post("/api/comments", response_model=CommentOut, status_code=202)
def submit_comment(body: CommentCreate, db: Session = Depends(get_db),
                   user: User = Depends(require_role("commenter"))):
    parent_id = None
    parent_author_id = None
    if body.parent_id:
        parent = db.get(Comment, parse_id(body.parent_id))
        if parent is None or parent.post_id != body.post_id or parent.status != "VISIBLE":
            raise ApiError(404, "PARENT_NOT_FOUND", "Parent comment not found")
        parent_author_id = parent.author_id
        # replies nest one level: attach to the top-level ancestor
        parent_id = parent.parent_id or parent.id

    comment = Comment(
        post_id=body.post_id, parent_id=parent_id, parent_author_id=parent_author_id,
        author_id=user.id, author_username=user.username, body=body.body, status="PENDING",
    )
    db.add(comment)
    db.commit()
    db.refresh(comment)
    events.publish_safe("CommentSubmitted", submitted_payload(comment))  # resend loop covers failures
    return to_out(comment)


@app.get("/api/comments", response_model=CommentList)
def list_comments(post_id: str = Query(min_length=1), db: Session = Depends(get_db),
                  user: Optional[User] = Depends(optional_user)):
    show = Comment.status.in_(["VISIBLE", "DELETED"])
    if user is not None:
        show = or_(show, (Comment.status == "PENDING") & (Comment.author_id == user.id))
    rows = db.scalars(
        select(Comment).where(Comment.post_id == post_id, show).order_by(Comment.created_at.asc())
    ).all()

    top = {c.id: to_out(c) for c in rows if c.parent_id is None}
    for c in rows:
        if c.parent_id in top and c.status != "DELETED":
            top[c.parent_id].replies.append(to_out(c))
    items = [t for t in top.values() if t.status != "DELETED" or t.replies]
    return CommentList(items=items)

@app.get("/api/comments/mine", response_model=CommentList)
def my_comments(status: Optional[str] = Query(default=None, pattern="^(PENDING|VISIBLE|REJECTED|DELETED)$"),
                db: Session = Depends(get_db), user: User = Depends(require_role("commenter"))):
    stmt = select(Comment).where(Comment.author_id == user.id)
    if status:
        stmt = stmt.where(Comment.status == status)
    rows = db.scalars(stmt.order_by(Comment.created_at.desc())).all()
    return CommentList(items=[to_out(c) for c in rows])

@app.put("/api/comments/{comment_id}", response_model=CommentOut)
def edit_comment(comment_id: str, body: CommentEdit, db: Session = Depends(get_db),
                 user: User = Depends(require_role("commenter"))):
    c = db.get(Comment, parse_id(comment_id))
    if c is None or (c.author_id != user.id and c.status != "VISIBLE"):
        raise ApiError(404, "NOT_FOUND", "Comment not found")
    if c.author_id != user.id:
        raise ApiError(403, "FORBIDDEN", "Only the author can edit this comment")
    if c.status != "VISIBLE":
        raise ApiError(409, "CONFLICT", f"Cannot edit a comment that is {c.status}")
    c.body = body.body
    db.commit()
    db.refresh(c)
    return to_out(c)


@app.delete("/api/comments/{comment_id}", status_code=204)
def delete_comment(comment_id: str, db: Session = Depends(get_db),
                   user: User = Depends(require_role("commenter"))):
    c = db.get(Comment, parse_id(comment_id))
    if c is None or (c.author_id != user.id and not user.is_admin and c.status != "VISIBLE"):
        raise ApiError(404, "NOT_FOUND", "Comment not found")
    if c.author_id != user.id and not user.is_admin:
        raise ApiError(403, "FORBIDDEN", "Only the author or an admin can delete this comment")
    c.status = "DELETED"
    db.commit()
    return Response(status_code=204)

@app.get("/api/comments/{comment_id}", response_model=CommentOut)
def get_comment(comment_id: str, db: Session = Depends(get_db),
                user: Optional[User] = Depends(optional_user)):
    c = db.get(Comment, parse_id(comment_id))
    if c is None:
        raise ApiError(404, "NOT_FOUND", "Comment not found")
    owner_or_admin = user is not None and (user.is_admin or user.id == c.author_id)
    if c.status == "VISIBLE" or owner_or_admin:
        return to_out(c)
    raise ApiError(404, "NOT_FOUND", "Comment not found")
