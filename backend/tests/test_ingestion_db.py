"""Ingestion against a real PostgreSQL database (pis_test)."""
from sqlalchemy import func, select

from app.connectors.gdelt.client import GdeltHttp
from app.connectors.gdelt.connector import GdeltGkgConnector
from app.core.config import Settings
from app.models import Article, IngestionRun, Source
from app.services.ingestion import run_ingestion
from tests.fake_gdelt import BASE, FakeGdelt


def connector(fake: FakeGdelt, **kw) -> GdeltGkgConnector:
    settings = Settings(gdelt_base_url=BASE, gdelt_max_attempts=2)
    return GdeltGkgConnector(settings, GdeltHttp(settings, transport=fake.transport(), sleep=lambda s: None), "english", **kw)


def count(sessions, model) -> int:
    with sessions() as s:
        return s.scalar(select(func.count()).select_from(model))


def test_ingest_and_rerun_without_duplicates(sessions, gkg_row):
    fake = FakeGdelt("20261208070000")
    fake.add("20261208070000", [gkg_row(i) for i in range(5)] + [gkg_row(99, collection="2")])
    first = run_ingestion(sessions, connector(fake))
    assert (first.status, first.fetched, first.inserted, first.rejected) == ("succeeded", 6, 5, 1)

    # Same slot again, explicitly: nothing new.
    again = run_ingestion(sessions, connector(fake, start="20261208070000", end="20261208070000"))
    assert (again.inserted, again.duplicates) == (0, 5)
    # The same article under a new GDELT record ID and a tracking parameter is still a duplicate.
    fake.latest = "20261208071500"
    fake.add("20261208071500", [gkg_row(100, url="https://example.org/news/1?utm_source=feed", date="20261208071500")])
    third = run_ingestion(sessions, connector(fake))
    assert (third.inserted, third.duplicates) == (0, 1)
    assert count(sessions, Article) == 5
    assert count(sessions, Source) == 1


def test_articles_keep_provenance(sessions, gkg_row):
    fake = FakeGdelt("20261208070000")
    fake.add("20261208070000", [gkg_row(1)])
    summary = run_ingestion(sessions, connector(fake))
    with sessions() as s:
        a = s.scalars(select(Article)).one()
        assert a.url and a.retrieved_at and a.provider_seen_at
        assert a.published_at is None and a.snippet is None
        assert str(a.ingestion_run_id) == summary.run_id
        assert s.get(Source, a.source_id).license_policy == "metadata_only"


def test_provider_failure_keeps_data_and_checkpoint(sessions, gkg_row):
    fake = FakeGdelt("20261208070000")
    fake.add("20261208070000", [gkg_row(1)])
    run_ingestion(sessions, connector(fake))

    # Next run: first slot fine, second keeps failing.
    fake.latest = "20261208073000"
    fake.add("20261208071500", [gkg_row(2, date="20261208071500")])
    fake.add("20261208073000", [gkg_row(3, date="20261208073000")])
    fake.fail["20261208073000"] = [503, 503]
    failed = run_ingestion(sessions, connector(fake))
    assert failed.status == "partial" and "gave up" in failed.error
    assert failed.checkpoint_after == "20261208071500"
    assert count(sessions, Article) == 2  # earlier data intact, committed slot kept

    # Provider recovers: the next run resumes exactly at the failed slot.
    resumed = run_ingestion(sessions, connector(fake))
    assert resumed.status == "succeeded"
    assert [b["cursor"] for b in resumed.batches] == ["20261208073000"]
    assert count(sessions, Article) == 3
    with sessions() as s:
        statuses = s.scalars(select(IngestionRun.status).order_by(IngestionRun.started_at)).all()
    assert statuses == ["succeeded", "partial", "succeeded"]


def test_total_failure_is_recorded(sessions):
    fake = FakeGdelt("20261208070000")
    fake.fail["20261208070000"] = [500, 500]
    fake.files["20261208070000"] = b""
    summary = run_ingestion(sessions, connector(fake))
    assert summary.status == "failed"
    with sessions() as s:
        run = s.scalars(select(IngestionRun)).one()
        assert run.status == "failed" and run.finished_at and run.error_message
        assert run.cursor_or_checkpoint is None


def test_migration_roundtrip(alembic_cfg, db_url):
    from alembic import command
    from sqlalchemy import inspect

    from app.core.database import make_engine

    command.downgrade(alembic_cfg, "base")
    engine = make_engine(db_url)
    assert not {"articles", "sources", "ingestion_runs", "article_locations", "geo_countries"} & set(inspect(engine).get_table_names())
    assert "spatial_ref_sys" in inspect(engine).get_table_names()  # PostGIS untouched
    command.upgrade(alembic_cfg, "head")
    assert {"articles", "sources", "ingestion_runs"} <= set(inspect(engine).get_table_names())
    engine.dispose()
