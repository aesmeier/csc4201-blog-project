import logging
import uuid

import events
from db import SessionLocal
from models import Post, ProcessedEvent

log = logging.getLogger("handlers")


def _decide(db, data: dict):
    """Return (event_type, payload) for a CommentSubmitted payload."""
    base = {"comment_id": data["comment_id"], "post_id": data["post_id"]}
    try:
        post = db.get(Post, uuid.UUID(str(data["post_id"])))
    except ValueError:
        post = None
    reason = None
    if post is None:
        reason = "POST_NOT_FOUND"
    elif post.status != "PUBLISHED":
        reason = "POST_NOT_PUBLISHED"
    elif not post.comments_enabled:
        reason = "COMMENTS_DISABLED"
    if reason:
        return "CommentRejected", {**base, "reason": reason}
    return "CommentAccepted", {
        **base,
        "post_title": post.title,
        "post_author_id": post.author_id,
        "comment_author_id": data["author_id"],
        "comment_author_username": data["author_username"],
        "parent_comment_author_id": data.get("parent_author_id"),
    }


def handle_event(envelope: dict) -> None:
    if envelope.get("type") != "CommentSubmitted":
        return
    event_id = envelope["event_id"]
    with SessionLocal() as db:
        if db.get(ProcessedEvent, event_id):
            log.info("duplicate event %s ignored", event_id)
            return
        event_type, payload = _decide(db, envelope["data"])
        events.publish(event_type, payload)  # raises on failure -> message is retried
        db.add(ProcessedEvent(event_id=event_id))
        db.commit()
