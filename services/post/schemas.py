from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class AuthorOut(BaseModel):
    id: str
    username: str


class PostCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1)
    categories: list[str] = Field(default_factory=list)
    status: Literal["draft", "published"] = "draft"
    comments_enabled: bool = True


class PostUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    body: Optional[str] = Field(default=None, min_length=1)
    categories: Optional[list[str]] = None
    status: Optional[Literal["draft", "published"]] = None
    comments_enabled: Optional[bool] = None


class PostSummary(BaseModel):
    id: str
    title: str
    excerpt: str
    author: AuthorOut
    categories: list[str]
    status: str
    comments_enabled: bool
    created_at: datetime
    published_at: Optional[datetime] = None


class PostDetail(PostSummary):
    body: str
    updated_at: datetime


class PostList(BaseModel):
    items: list[PostSummary]
    page: int
    page_size: int
    total: int


class RelatedList(BaseModel):
    items: list[PostSummary]


class CategoryOut(BaseModel):
    name: str
    post_count: int


class CategoryList(BaseModel):
    items: list[CategoryOut]
