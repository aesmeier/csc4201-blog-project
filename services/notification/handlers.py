"""Turns events into notifications. Safe to run twice for the same event: a unique key on
(user, type, post-or-comment) means a redelivered event creates nothing new and sends no
second email."""
import logging
from typing import List, Optional, Tuple

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

import mailer
from db import SessionLocal
from models import Notification, Preference, Subscription, UserContact

log = logging.getLogger("handlers")

# (email address, message, link) to send after the transaction commits
EmailJob = Tuple[str, str, str]


def get_prefs(db: Session, user_id: str) -> Preference:
    pref = db.get(Preference, user_id)
    return pref or Preference(
        user_id=user_id, email_enabled=True, notify_new_comments=True, notify_replies=True
    )


def notify(db: Session, user_id: str, ntype: str, message: str, link: str, ref: str) -> Optional[EmailJob]:
    """Create one notification. Returns an email job only if it is new and email is enabled."""
    new_id = db.execute(
        pg_insert(Notification)
        .values(user_id=user_id, type=ntype, message=message, link=link, ref_key=ref, read=False)
        .on_conflict_do_nothing(constraint="uq_notification_ref")
        .returning(Notification.id)
    ).scalar()
    if new_id is None:
        return None  # already notified for this event
    if not get_prefs(db, user_id).email_enabled:
        return None
    contact = db.get(UserContact, user_id)
    return (contact.email, message, link) if contact else None


def on_user_registered(db: Session, data: dict) -> List[EmailJob]:
    uid = str(data["user_id"])
    contact = db.get(UserContact, uid)
    if contact is None:
        db.add(UserContact(user_id=uid, username=data.get("username", ""), email=data["email"]))
    else:
        contact.username = data.get("username", contact.username)
        contact.email = data["email"]
    if db.get(Preference, uid) is None:
        db.add(Preference(user_id=uid))
    return []


def on_post_published(db: Session, data: dict) -> List[EmailJob]:
    post_id = str(data["post_id"])
    author_id = str(data["author_id"])
    author = data.get("author_username") or "Someone"
    categories = data.get("categories") or []

    match = [and_(Subscription.target_type == "author", Subscription.target_id == author_id)]
    if categories:
        match.append(and_(Subscription.target_type == "category", Subscription.target_id.in_(categories)))
    subscribers = set(db.scalars(select(Subscription.user_id).where(or_(*match)).distinct()).all())
    subscribers.discard(author_id)  # never notify the author about their own post

    message = f'{author} published "{data.get("title", "a new post")}"'
    link = f"/posts/{post_id}"
    jobs = []
    for uid in subscribers:  # a set, so each user is notified once per post
        job = notify(db, uid, "NEW_POST", message, link, post_id)
        if job:
            jobs.append(job)
    return jobs


def on_comment_accepted(db: Session, data: dict) -> List[EmailJob]:
    comment_id = str(data["comment_id"])
    post_id = str(data["post_id"])
    title = data.get("post_title", "a post")
    commenter_id = str(data.get("comment_author_id"))
    commenter = data.get("comment_author_username") or "Someone"
    post_author_id = data.get("post_author_id")
    parent_author_id = data.get("parent_comment_author_id")
    link = f"/posts/{post_id}#comment-{comment_id}"

    targets = {}
    # A reply notice is more specific, so it wins when one person is both parent and post author.
    if parent_author_id and str(parent_author_id) != commenter_id:
        targets[str(parent_author_id)] = (
            "NEW_REPLY", f'{commenter} replied to your comment on "{title}"'
        )
    if post_author_id and str(post_author_id) != commenter_id and str(post_author_id) not in targets:
        targets[str(post_author_id)] = ("NEW_COMMENT", f'{commenter} commented on your post "{title}"')

    jobs = []
    for uid, (ntype, message) in targets.items():
        prefs = get_prefs(db, uid)
        if ntype == "NEW_REPLY" and not prefs.notify_replies:
            continue
        if ntype == "NEW_COMMENT" and not prefs.notify_new_comments:
            continue
        job = notify(db, uid, ntype, message, link, comment_id)
        if job:
            jobs.append(job)
    return jobs


HANDLERS = {
    "UserRegistered": on_user_registered,
    "PostPublished": on_post_published,
    "CommentAccepted": on_comment_accepted,
}


def handle_event(envelope: dict) -> None:
    handler = HANDLERS.get(envelope["type"])
    if handler is None:
        return
    with SessionLocal() as db:
        jobs = handler(db, envelope["data"])
        db.commit()
    for to, message, link in jobs:  # email only after the inbox entry is stored
        mailer.send_async(to, message, link)
