import logging
import uuid

from sqlalchemy import update

from db import SessionLocal
from models import Comment, ProcessedEvent

log = logging.getLogger("handlers")


def _cid(value):
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def handle_event(envelope: dict) -> None:
    etype = envelope.get("type")
    if etype not in ("CommentAccepted", "CommentRejected", "PostDeleted"):
        return
    event_id = envelope["event_id"]
    data = envelope["data"]
    with SessionLocal() as db:
        if db.get(ProcessedEvent, event_id):
            log.info("duplicate event %s ignored", event_id)
            return

        if etype == "PostDeleted":
            db.execute(
                update(Comment)
                .where(Comment.post_id == str(data["post_id"]), Comment.status != "DELETED")
                .values(status="DELETED")
            )
        else:
            cid = _cid(data.get("comment_id"))
            comment = db.get(Comment, cid) if cid else None
            if comment is not None and comment.status == "PENDING":
                if etype == "CommentAccepted":
                    comment.status = "VISIBLE"
                    comment.rejection_reason = None
                else:
                    comment.status = "REJECTED"
                    comment.rejection_reason = data.get("reason")

        db.add(ProcessedEvent(event_id=event_id))
        db.commit()
