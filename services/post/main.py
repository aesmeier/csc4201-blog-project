import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

from fastapi import Depends, FastAPI, Query
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

import errors
import events
from db import get_db, init_db
from errors import ApiError
from handlers import handle_event
from models import Category, Post, ProcessedEvent, post_categories
from schemas import (
    AuthorOut, CategoryList, CategoryOut, PostCreate, PostDetail, PostList,
    PostSummary, PostUpdate, RelatedList,
)
from security import User, optional_user, require_role


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    events.start_consumer("post-service", ["CommentSubmitted"], handle_event)
    yield


app = FastAPI(
    title="Post Service",
    description="Posts and categories",
    docs_url="/api/posts/docs",
    openapi_url="/api/posts/openapi.json",
    lifespan=lifespan,
)
errors.install(app)


@app.get("/healthz")
@app.get("/api/posts/healthz")
def healthz():
    return {"status": "ok"}


def excerpt(body: str, n: int = 200) -> str:
    body = body.strip()
    return body if len(body) <= n else body[:n].rstrip() + "�"


def to_summary(p: Post) -> PostSummary:
    return PostSummary(
        id=str(p.id), title=p.title, excerpt=excerpt(p.body),
        author=AuthorOut(id=p.author_id, username=p.author_username),
        categories=sorted(c.name for c in p.categories),
        status=p.status, comments_enabled=p.comments_enabled,
        created_at=p.created_at, published_at=p.published_at,
    )


def to_detail(p: Post) -> PostDetail:
    return PostDetail(**to_summary(p).model_dump(), body=p.body, updated_at=p.updated_at)


def visible(user: Optional[User]):
    """Published posts are public; drafts only for their author and admins."""
    if user is None:
        return Post.status == "published"
    if user.is_admin:
        return Post.id.is_not(None)
    return or_(Post.status == "published", Post.author_id == user.id)


@app.get("/api/categories", response_model=CategoryList)
def list_categories(db: Session = Depends(get_db)):
    rows = db.execute(
        select(Category.name, func.count(Post.id))
        .select_from(Category)
        .outerjoin(post_categories, post_categories.c.category_id == Category.id)
        .outerjoin(Post, and_(Post.id == post_categories.c.post_id, Post.status == "published"))
        .group_by(Category.name)
        .order_by(Category.name)
    ).all()
    return CategoryList(items=[CategoryOut(name=n, post_count=c) for n, c in rows])


@app.get("/api/posts", response_model=PostList)
def list_posts(
    category: Optional[str] = None,
    author: Optional[str] = None,
    date_from: Optional[datetime] = Query(default=None, alias="from"),
    date_to: Optional[datetime] = Query(default=None, alias="to"),
    q: Optional[str] = None,
    sort: str = Query(default="date_desc", pattern="^(date_desc|date_asc|relevance)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: Optional[User] = Depends(optional_user),
):
    when = func.coalesce(Post.published_at, Post.created_at)
    filters = [Post.status == "published"]
    if category:
        filters.append(Post.categories.any(Category.name == category.strip().lower()))
    if author:
        filters.append(or_(Post.author_id == author, Post.author_username == author))
    if date_from:
        filters.append(when >= date_from)
    if date_to:
        filters.append(when <= date_to)
    pat = f"%{q}%" if q else None
    if pat:
        filters.append(or_(Post.title.ilike(pat), Post.body.ilike(pat)))

    total = db.scalar(select(func.count()).select_from(Post).where(*filters)) or 0

    stmt = select(Post).where(*filters)
    if sort == "date_asc":
        stmt = stmt.order_by(when.asc())
    elif sort == "relevance" and pat:
        stmt = stmt.order_by(case((Post.title.ilike(pat), 1), else_=0).desc(), when.desc())
    else:
        stmt = stmt.order_by(when.desc())
    rows = db.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all()

    return PostList(items=[to_summary(p) for p in rows], page=page, page_size=page_size, total=total)


def get_category_objs(db: Session, names: list[str]) -> list[Category]:
    out = []
    for raw in dict.fromkeys(n.strip().lower() for n in names if n.strip()):
        cat = db.scalar(select(Category).where(Category.name == raw))
        if cat is None:
            cat = Category(name=raw)
            db.add(cat)
            db.flush()
        out.append(cat)
    return out


def parse_id(post_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(post_id)
    except ValueError:
        raise ApiError(404, "NOT_FOUND", "Post not found")


def load_visible(db: Session, post_id: str, user: Optional[User]) -> Post:
    post = db.scalar(select(Post).where(Post.id == parse_id(post_id), visible(user)))
    if post is None:
        raise ApiError(404, "NOT_FOUND", "Post not found")
    return post


def publish_post_event(p: Post) -> None:
    events.publish_safe("PostPublished", {
        "post_id": str(p.id), "title": p.title,
        "author_id": p.author_id, "author_username": p.author_username,
        "categories": sorted(c.name for c in p.categories),
        "published_at": events.iso(p.published_at),
    })

@app.get("/api/posts/mine", response_model=PostList)
def my_posts(status: Optional[str] = Query(default=None, pattern="^(draft|published)$"),
             page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100),
             db: Session = Depends(get_db), user: User = Depends(require_role("poster"))):
    filters = [Post.author_id == user.id]
    if status:
        filters.append(Post.status == status)
    total = db.scalar(select(func.count()).select_from(Post).where(*filters)) or 0
    rows = db.scalars(select(Post).where(*filters).order_by(Post.updated_at.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return PostList(items=[to_summary(p) for p in rows], page=page, page_size=page_size, total=total)

@app.get("/api/posts/{post_id}", response_model=PostDetail)
def get_post(post_id: str, db: Session = Depends(get_db), user: Optional[User] = Depends(optional_user)):
    return to_detail(load_visible(db, post_id, user))


@app.get("/api/posts/{post_id}/related", response_model=RelatedList)
def related_posts(post_id: str, db: Session = Depends(get_db), user: Optional[User] = Depends(optional_user)):
    post = load_visible(db, post_id, user)
    cat_ids = [c.id for c in post.categories]
    if not cat_ids:
        return RelatedList(items=[])
    shared = func.count(post_categories.c.category_id)
    rows = db.execute(
        select(Post)
        .join(post_categories, post_categories.c.post_id == Post.id)
        .where(post_categories.c.category_id.in_(cat_ids), Post.id != post.id, Post.status == "published")
        .group_by(Post.id)
        .order_by(shared.desc(), Post.published_at.desc())
        .limit(5)
    ).scalars().all()
    return RelatedList(items=[to_summary(p) for p in rows])


@app.post("/api/posts", response_model=PostDetail, status_code=201)
def create_post(body: PostCreate, db: Session = Depends(get_db), user: User = Depends(require_role("poster"))):
    post = Post(
        title=body.title, body=body.body, author_id=user.id, author_username=user.username,
        status=body.status, comments_enabled=body.comments_enabled,
    )
    post.categories = get_category_objs(db, body.categories)
    if body.status == "published":
        post.published_at = datetime.now(timezone.utc)
    db.add(post)
    db.commit()
    db.refresh(post)
    if post.status == "published":
        publish_post_event(post)
    return to_detail(post)

@app.post("/api/posts/{post_id}/publish", response_model=PostDetail)
def publish_post(post_id: str, db: Session = Depends(get_db),
                 user: User = Depends(require_role("poster"))):
    post = load_visible(db, post_id, user)
    if post.author_id != user.id and not user.is_admin:
        raise ApiError(403, "FORBIDDEN", "Only the author or an admin can publish this post")
    if post.status == "published":
        raise ApiError(409, "CONFLICT", "Post is already published")
    post.status = "published"
    post.published_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(post)
    publish_post_event(post)
    return to_detail(post)

@app.put("/api/posts/{post_id}", response_model=PostDetail)
@app.patch("/api/posts/{post_id}", response_model=PostDetail)
def update_post(post_id: str, body: PostUpdate, db: Session = Depends(get_db),
                user: User = Depends(require_role("poster"))):
    post = load_visible(db, post_id, user)
    if post.author_id != user.id and not user.is_admin:
        raise ApiError(403, "FORBIDDEN", "Only the author or an admin can edit this post")
    from datetime import timezone
    newly_published = False
    if body.title is not None:
        post.title = body.title
    if body.body is not None:
        post.body = body.body
    if body.comments_enabled is not None:
        post.comments_enabled = body.comments_enabled
    if body.categories is not None:
        post.categories = get_category_objs(db, body.categories)
    if body.status is not None and body.status != post.status:
        if body.status == "published":
            post.published_at = datetime.now(timezone.utc)
            newly_published = True
        post.status = body.status
    db.commit()
    db.refresh(post)
    if newly_published:
        publish_post_event(post)
    return to_detail(post)


@app.delete("/api/posts/{post_id}", status_code=204)
def delete_post(post_id: str, db: Session = Depends(get_db), user: User = Depends(require_role("poster"))):
    post = load_visible(db, post_id, user)
    if post.author_id != user.id and not user.is_admin:
        raise ApiError(403, "FORBIDDEN", "Only the author or an admin can delete this post")
    pid = str(post.id)
    db.delete(post)
    db.commit()
    events.publish_safe("PostDeleted", {"post_id": pid})