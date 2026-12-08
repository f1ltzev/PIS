"""Plan v1.1 model foundation: source registry, freshness, source class and evidence states."""
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from app.models import Event
from app.models.source_registry import SourceRegistry
from app.repositories.events import refresh_evidence
from app.services.taxonomy import EVIDENCE_STATES, SOURCE_CLASSES
from app.sources.registry import BY_FEED, MANIFEST, freshness, sync_registry
from tests.test_events import api, geo, ingested  # noqa: F401 - fixtures

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
ago = lambda **kw: NOW - timedelta(**kw)  # noqa: E731


def test_freshness_uses_each_sources_thresholds():
    f = lambda ok, bad=None: freshness(NOW, ok, bad, 900, 3600)  # noqa: E731
    assert f(None) == "unknown"
    assert f(None, ago(minutes=1)) == "unavailable"
    assert f(ago(minutes=15)) == "fresh"
    assert f(ago(minutes=16)) == "delayed"
    assert f(ago(minutes=61)) == "stale"
    # Failing since the last success, and past the stale threshold: the source is down.
    assert f(ago(hours=2), ago(minutes=5)) == "unavailable"
    # A failure while still within thresholds only delays.
    assert f(ago(minutes=30), ago(minutes=5)) == "delayed"
    # A slow satellite product is not stale after an hour.
    assert freshness(NOW, ago(hours=5), None, 6 * 3600, 24 * 3600) == "fresh"


def test_manifest_is_consistent():
    assert len({s.source_id for s in MANIFEST}) == len(MANIFEST) == len(BY_FEED)
    for s in MANIFEST:
        assert s.source_class in SOURCE_CLASSES
        assert 0 < s.delayed_after_s <= s.stale_after_s and s.polling_interval_s <= s.delayed_after_s
        if s.authentication_type != "none":
            assert not s.enabled, f"{s.source_id} needs credentials the operator must configure first"


def test_sync_keeps_operator_choice(sessions):
    with sessions() as s, s.begin():
        assert sync_registry(s) == len(MANIFEST)
        s.execute(update(SourceRegistry).where(SourceRegistry.source_id == "gdacs-alerts").values(enabled=False, display_name="x"))
    with sessions() as s, s.begin():
        sync_registry(s)
    with sessions() as s:
        row = s.get(SourceRegistry, "gdacs-alerts")
        assert row.enabled is False and row.display_name == "GDACS disaster alerts"


def test_sources_api_reports_freshness(api, sessions):
    with sessions() as s, s.begin():
        sync_registry(s)
    items = {i["source_id"]: i for i in api.get("/api/v1/sources").json()["items"]}
    assert items["gdelt-events"]["freshness"] == "fresh" and items["gdelt-events"]["source_class"] == "news_reporting"
    assert items["gdelt-gkg-english"]["freshness"] == "fresh" and items["gdelt-gkg-english"]["last_success_at"]
    assert items["usgs-earthquakes"]["freshness"] == "unknown" and items["usgs-earthquakes"]["source_class"] == "official_measurement"
    assert items["nasa-firms"]["enabled"] is False and items["nasa-firms"]["freshness"] == "unknown"
    assert "error_message" not in items["gdelt-events"] and "last_error" not in items["gdelt-events"]


def test_evidence_refresh_keeps_non_automatic_states(ingested):
    sessions = ingested[0]
    with sessions() as s, s.begin():
        kyiv, protest = s.scalars(select(Event).order_by(Event.category)).all()
        assert kyiv.source_class == "news_reporting"
        s.execute(update(Event).where(Event.id == kyiv.id).values(status="officially_confirmed", n_articles=0))
        s.execute(update(Event).where(Event.id == protest.id).values(status="unverified", n_articles=0))
    with sessions() as s, s.begin():
        refresh_evidence(s)
    with sessions() as s:
        k, p = s.get(Event, kyiv.id), s.get(Event, protest.id)
        assert (k.status, k.n_articles) == ("officially_confirmed", 2)
        assert (p.status, p.n_articles) == ("reported", 1)


@pytest.mark.parametrize("column,value", [("status", "verified"), ("source_class", "rumour")])
def test_database_rejects_unknown_states(ingested, column, value):
    sessions = ingested[0]
    with sessions() as s, pytest.raises(DBAPIError, match=f"ck_events_{column}"):
        s.execute(text(f"UPDATE events SET {column} = :v"), {"v": value})
    assert "retracted" in EVIDENCE_STATES and "officially_confirmed" in EVIDENCE_STATES


def test_events_filter_accepts_new_states(api):
    r = api.get("/api/v1/events", params={"country_id": "UKR", "status": "officially_confirmed,retracted"})
    assert r.status_code == 200 and r.json()["total"] == 0
