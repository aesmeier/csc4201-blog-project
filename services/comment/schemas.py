from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class AuthorOut(BaseModel):
    id: str
    username: str


class CommentCreate(BaseModel):
    post_id: str = Field(min_length=1, max_length=64)
    body: str = Field(min_length=1, max_length=5000)
    parent_id: Optional[str] = None

class CommentEdit(BaseModel):
    body: str = Field(min_length=1, max_length=2000)

class CommentOut(BaseModel):
    id: str
    post_id: str
    parent_id: Optional[str] = None
    author: AuthorOut
    body: str
    status: str
    reason: Optional[str] = None
    created_at: datetime
    replies: list["CommentOut"] = Field(default_factory=list)


class CommentList(BaseModel):
    items: list[CommentOut]
