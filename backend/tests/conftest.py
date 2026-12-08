"""Shared fixtures.

Database tests run against TEST_DATABASE_URL (the pis_test database from infra/), migrated
to head once per session and emptied before each test. They are skipped when it is unreachable.
"""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.config import BACKEND_DIR, get_settings
from app.core.database import make_engine


def _gkg_row(i: int, *, url: str | None = None, title: str | None = "Title {i}", collection: str = "1",
             date: str = "20261208070000", translation: str = "", locations: str = "") -> str:
    """A synthetic GKG 2.1 row (27 tab-separated columns). Test data only; example.org URLs."""
    cols = [""] * 27
    cols[0] = f"{date}-{i}"
    cols[1] = date
    cols[2] = collection
    cols[3] = "example.org"
    cols[4] = url or f"https://example.org/news/{i}"
    cols[7] = "TAX_A;TAX_B;TAX_A"
    cols[10] = locations
    cols[11] = "person one;person two"
    cols[13] = "org one"
    cols[15] = "-1.5,2,3.5,5.5,20,0.5,100"
    cols[25] = translation
    cols[26] = f"<PAGE_TITLE>{title.format(i=i)}</PAGE_TITLE>" if title else ""
    return "\t".join(cols)


@pytest.fixture
def gkg_row():
    return _gkg_row


@pytest.fixture(scope="session")
def db_url():
    url = get_settings().test_database_url
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    engine = make_engine(url)
    try:
        with engine.connect():
            pass
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"test database unavailable: {type(exc).__name__}")
    finally:
        engine.dispose()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.attributes["db_url"] = url
    cfg.attributes["configure_logger"] = False
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    return url


@pytest.fixture
def sessions(db_url):
    engine = make_engine(db_url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE hazards, source_registry, review_items, event_sources, provider_events, events, articles, sources, ingestion_runs, article_locations CASCADE"))
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def alembic_cfg(db_url):
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.attributes["db_url"] = db_url
    cfg.attributes["configure_logger"] = False
    return cfg
