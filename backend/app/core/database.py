from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def _connect_args(url: str) -> dict:
    """Driver-specific connection options. pg8000 is the local default (pure Python); psycopg on Linux."""
    driver = make_url(url).get_driver_name()
    if driver == "pg8000":
        # Socket timeout: applies to connecting and to each round trip.
        return {"timeout": 10, "application_name": "pis-backend"}
    if driver == "psycopg":
        return {"connect_timeout": 3, "application_name": "pis-backend"}
    return {}


def make_engine(url: str, **kw) -> Engine:
    opts = {"pool_pre_ping": True, "pool_size": 5, "max_overflow": 5} if "poolclass" not in kw else {}
    return create_engine(url, connect_args=_connect_args(url), **opts, **kw)


@lru_cache
def get_engine() -> Engine:
    return make_engine(get_settings().database_url)


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """FastAPI dependency: one session per request."""
    with get_sessionmaker()() as session:
        yield session
