from datetime import datetime
from typing import List

from pydantic import BaseModel, Field


class NotificationOut(BaseModel):
    id: str
    type: str
    message: str
    link: str
    read: bool
    created_at: datetime


class NotificationPage(BaseModel):
    items: List[NotificationOut]
    page: int
    page_size: int
    total: int


class UnreadCount(BaseModel):
    unread: int


class SubscriptionIn(BaseModel):
    target_type: str = Field(pattern="^(author|category)$")
    target_id: str = Field(min_length=1, max_length=64)


class SubscriptionOut(BaseModel):
    id: str
    target_type: str
    target_id: str
    created_at: datetime


class SubscriptionList(BaseModel):
    items: List[SubscriptionOut]


class Preferences(BaseModel):
    email_enabled: bool = True
    notify_new_comments: bool = True
    notify_replies: bool = True
