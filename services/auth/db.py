import logging
import os
import time

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker

log = logging.getLogger("db")

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://blog:change-me@localhost:5432/blog")

engine = create_engine(DATABASE_URL, pool_pre_ping=True, pool_size=10, max_overflow=10)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_database() -> None:
    """Create this service's database if it does not exist yet."""
    url = make_url(DATABASE_URL)
    name = url.database
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}
            ).scalar()
            if not exists:
                try:
                    conn.execute(text(f'CREATE DATABASE "{name}"'))
                    log.info("created database %s", name)
                except Exception:  # noqa: BLE001  (another replica may have created it)
                    log.info("database %s already exists", name)
    finally:
        admin.dispose()


def init_db(retries: int = 40, delay: float = 3.0) -> None:
    """Create the database and tables, waiting for Postgres if necessary."""
    import models  # noqa: F401  (registers tables on Base.metadata)

    for attempt in range(1, retries + 1):
        try:
            ensure_database()
            Base.metadata.create_all(engine)
            log.info("database ready")
            return
        except Exception as exc:  # noqa: BLE001
            log.warning("database not ready (%s/%s): %s", attempt, retries, exc)
            time.sleep(delay)
    raise RuntimeError("database never became available")
