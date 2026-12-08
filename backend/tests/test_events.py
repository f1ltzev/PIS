"""Events: parsing, grouping, evidence states, stub completion and the events API."""
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.connectors.gdelt.client import GdeltHttp
from app.connectors.gdelt.connector import GdeltGkgConnector
from app.connectors.gdelt.events import EXPORT_SUFFIX, MENTIONS_SUFFIX, GdeltEventsConnector, parse_event, parse_mention
from app.core.config import Settings
from app.core.database import get_session
from app.core.redis import get_redis
from app.main import create_app
from app.models import Article, Event, EventSource, ProviderEvent
from app.repositories.events import EventPersister, cluster_key, refresh_evidence
from app.repositories.event_queries import status_reason
from app.services.geo_resolver import GeoIndex
from app.services.ingestion import run_ingestion
from tests.fake_gdelt import BASE, FakeGdelt
from tests.test_map_api import NoCache

KYIV_GEO = ("4", "Kyiv, Kyyiv, Misto, Ukraine", "UP", "UP12", "50.45", "30.52", "-1044367")
LVIV_GEO = ("2", "L'viv, Ukraine", "UP", "UP15", "49.8", "24.0", "UP15")
UKR_GEO = ("1", "Ukraine", "UP", "UP", "49", "32", "UP")
NOWHERE_GEO = ("4", "Atlantis", "XX", "XX01", "10", "10", "-1")


def event_row(eid: int, slot: str, *, root: str = "19", code: str = "190", day: str | None = None, geo=KYIV_GEO,
              a1: tuple[str, str] = ("UKRAINE", "UKR"), a2: tuple[str, str] = ("", ""), url: str | None = None,
              is_root: str = "1") -> str:
    """A synthetic GDELT 2.0 Events export row (61 columns). Test data only."""
    c = [""] * 61
    c[0], c[1] = str(eid), day or slot[:8]
    c[6], c[7], c[16], c[17] = a1[0], a1[1], a2[0], a2[1]
    c[25], c[26], c[27], c[28], c[29], c[30] = is_root, code, code, root, "4", "-10.0"
    c[31], c[32], c[33], c[34] = "3", "1", "3", "-5.5"
    c[51], c[52], c[53], c[54], c[56], c[57], c[58] = geo
    c[59], c[60] = slot, url or f"https://example.org/e/{eid}"
    return "\t".join(c)


def mention_row(eid: int, slot: str, url: str, source: str, *, kind: str = "1", confidence: str = "80") -> str:
    c = [""] * 16
    c[0], c[1], c[2], c[3], c[4], c[5], c[11] = str(eid), slot, slot, kind, source, url, confidence
    return "\t".join(c)


def recent_slot(minutes_ago: int = 0) -> str:
    now = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    return now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0).strftime("%Y%m%d%H%M%S")


# --- parsing -----------------------------------------------------------------------------------

def test_parse_event_keeps_taxonomy_root_events_with_location():
    slot = "20261208080000"
    r = parse_event(event_row(1, slot).split("\t"))
    assert (r.cameo_root, r.precision, r.geo_feature_id, r.event_date) == ("19", "city", "-1044367", date(2026, 12, 8))
    assert parse_event(event_row(2, slot, root="04", code="040").split("\t")) is None  # consultation: not a map event
    assert parse_event(event_row(3, slot, is_root="0").split("\t")) is None  # not from the lead paragraph
    assert parse_event(event_row(4, slot, day="20161210").split("\t")) is None  # retrospective reference
    assert parse_event(event_row(5, slot, geo=("0", "", "", "", "", "", "")).split("\t")) is None  # no location
    assert parse_event(event_row(6, slot).split("\t")[:40]) is None  # malformed
    assert parse_event(event_row(7, slot, geo=UKR_GEO).split("\t")).precision == "country"
    assert parse_event(event_row(8, slot, geo=LVIV_GEO).split("\t")).precision == "admin1"


def test_parse_mention_web_only():
    m = parse_mention(mention_row(1, "20261208080000", "https://other.org/a", "other.org").split("\t"))
    assert (m.provider_event_id, m.source_name, m.confidence) == ("1", "other.org", 80)
    assert parse_mention(mention_row(1, "20261208080000", "https://x.org/a", "x.org", kind="2").split("\t")) is None
    assert parse_mention(mention_row(1, "20261208080000", "doi:10/abc", "x.org").split("\t")) is None


def test_cluster_key_is_conservative():
    slot = "20261208080000"
    a = parse_event(event_row(1, slot).split("\t"))
    b = parse_event(event_row(2, slot, code="193").split("\t"))  # same root, place, day and actors
    c = parse_event(event_row(3, slot, a2=("RUSSIA", "RUS")).split("\t"))  # different actors
    d = parse_event(event_row(4, slot, root="18", code="180").split("\t"))  # different type
    assert cluster_key(a) == cluster_key(b)
    assert len({cluster_key(a), cluster_key(c), cluster_key(d)}) == 3


def test_status_reason_explains_copies():
    assert "2 independent" in status_reason("corroborated", 3, 3, 2)
    assert "copies of one headline" in status_reason("reported", 2, 2, 1)
    assert "Only one site" in status_reason("reported", 4, 1, 1)


# --- ingestion against PostgreSQL ------------------------------------------------------------

@pytest.fixture
def geo(sessions):
    with sessions() as s, s.begin():
        s.execute(text("TRUNCATE geo_countries, geo_regions, geo_cities CASCADE"))
        s.execute(text("INSERT INTO geo_countries VALUES ('UKR', 'Ukraine', '{UP}')"))
        s.execute(text("INSERT INTO geo_regions VALUES ('UKR-4826', 'UKR', 'Kyiv', '{UP12}'), ('UKR-322', 'UKR', 'Lviv', '{UP15}')"))
        s.execute(text("INSERT INTO geo_cities VALUES ('1159151495', 'UKR', 'UKR-4826', '{Kyiv,Kiev}', 50.4353, 30.5147)"))
    return sessions


def http(fake: FakeGdelt) -> tuple[Settings, GdeltHttp]:
    settings = Settings(gdelt_base_url=BASE, gdelt_max_attempts=2)
    return settings, GdeltHttp(settings, transport=fake.transport(), sleep=lambda s: None)


def ingest_events(sessions, fake: FakeGdelt, **kw):
    settings, h = http(fake)
    with sessions() as s:
        persister = EventPersister(GeoIndex.load(s))
    return run_ingestion(sessions, GdeltEventsConnector(settings, h, **kw), persister)


def scalar(sessions, stmt):
    with sessions() as s:
        return s.scalar(stmt)


@pytest.fixture
def ingested(geo, gkg_row):
    """GKG has article A ("Strike on Kyiv"); the events slot has one Kyiv event reported by A and a stub URL B,
    a country-level protest, an out-of-scope consultation and an event at a place the map lacks."""
    slot = recent_slot()
    fake = FakeGdelt(slot)
    fake.add(slot, [gkg_row(1, title="Strike on Kyiv", url="https://example.org/a", date=slot)])
    settings, h = http(fake)
    run_ingestion(geo, GdeltGkgConnector(settings, h, "english"))
    fake.add_file(slot, EXPORT_SUFFIX, [
        event_row(101, slot, url="https://example.org/a"),
        event_row(102, slot, code="193", url="https://www.example.net/b"),  # same event, another site (stub)
        event_row(103, slot, root="14", code="140", geo=UKR_GEO, url="https://example.org/c"),
        event_row(104, slot, root="04", code="040"),
        event_row(105, slot, geo=NOWHERE_GEO),
    ])
    fake.add_file(slot, MENTIONS_SUFFIX, [
        mention_row(101, slot, "https://example.org/a", "example.org"),  # already its source: no duplicate link
        mention_row(103, slot, "https://other.org/c2", "other.org", kind="2"),  # not a web mention
    ])
    summary = ingest_events(geo, fake)
    return geo, fake, slot, summary


def test_events_grouped_and_linked(ingested):
    sessions, _, _, summary = ingested
    assert summary.status == "succeeded"
    assert summary.inserted == 3  # 101, 102 (one event) and 103; 104 out of scope, 105 unmatched
    batch = summary.batches[0]
    assert (batch["events_created"], batch["unmatched_location"], batch["article_stubs"]) == (2, 1, 2)
    with sessions() as s:
        kyiv = s.scalars(select(Event).where(Event.category == "conflict")).one()
        assert (kyiv.location_precision, kyiv.city_id, kyiv.region_id) == ("city", "1159151495", "UKR-4826")
        assert kyiv.geom is not None and kyiv.actors == ["UKRAINE"]
        assert (kyiv.n_articles, kyiv.n_domains, kyiv.n_independent, kyiv.status) == (2, 2, 2, "corroborated")
        protest = s.scalars(select(Event).where(Event.category == "protest")).one()
        assert protest.location_precision == "country" and protest.geom is None and protest.region_id is None
        assert protest.status == "reported"
        stub = s.scalars(select(Article).where(Article.url == "https://www.example.net/b")).one()
        assert stub.title is None and stub.provider_record_id is None and stub.geo_resolved_at is not None


def test_rerun_is_idempotent(ingested):
    sessions, fake, slot, _ = ingested
    counts = lambda: tuple(scalar(sessions, select(func.count()).select_from(m)) for m in (Event, ProviderEvent, EventSource, Article))
    before = counts()
    again = ingest_events(sessions, fake, start=slot, end=slot)
    assert again.inserted == 0 and again.duplicates == 3
    assert counts() == before


def test_later_mention_links_older_event_and_copy_lowers_status(ingested, gkg_row):
    sessions, fake, slot, _ = ingested
    nxt = (datetime.strptime(slot, "%Y%m%d%H%M%S") + timedelta(minutes=15)).strftime("%Y%m%d%H%M%S")
    fake.latest = nxt
    fake.add_file(nxt, EXPORT_SUFFIX, [])
    fake.add_file(nxt, MENTIONS_SUFFIX, [mention_row(103, nxt, "https://other.org/c2", "other.org")])
    ingest_events(sessions, fake)
    with sessions() as s:
        protest = s.scalars(select(Event).where(Event.category == "protest")).one()
        assert (protest.n_articles, protest.n_independent, protest.status) == (2, 2, "corroborated")

    # GKG now sees article B: it carries the same headline as A, so B is a copy, not a second source.
    row_b = gkg_row(2, title="Strike on Kyiv", url="https://www.example.net/b", date=nxt).split("\t")
    row_b[3] = "example.net"  # the publishing site (GKG source column)
    row_b = "\t".join(row_b)
    fake.add(nxt, [row_b])
    settings, h = http(fake)
    summary = run_ingestion(sessions, GdeltGkgConnector(settings, h, "english"))
    assert summary.updated == 1 and summary.inserted == 0
    with sessions() as s, s.begin():
        refresh_evidence(s)
    with sessions() as s:
        b = s.scalars(select(Article).where(Article.url == "https://www.example.net/b")).one()
        assert b.title == "Strike on Kyiv" and b.provider_record_id and b.geo_resolved_at is None
        kyiv = s.scalars(select(Event).where(Event.category == "conflict")).one()
        assert (kyiv.n_domains, kyiv.n_independent, kyiv.status) == (2, 1, "reported")


# --- API --------------------------------------------------------------------------------------

@pytest.fixture
def api(ingested):
    sessions = ingested[0]
    app = create_app()

    def session_override():
        with sessions() as s:
            yield s

    app.dependency_overrides[get_session] = session_override
    app.dependency_overrides[get_redis] = NoCache
    with TestClient(app) as client:
        yield client


def test_map_events(api):
    planet = api.get("/api/v1/map/events").json()
    assert planet["level"] == "planet"
    assert planet["countries"] == [{"id": "UKR", "n": 2, "conflict": 1, "corroborated": 1}]
    d = api.get("/api/v1/map/events", params={"country_id": "UKR"}).json()
    assert (d["total"], d["country_only"], d["truncated"]) == (2, 1, False)
    [item] = d["items"]
    assert item["geometry"] == {"type": "Point", "coordinates": [30.5147, 50.4353]}  # at the map city
    assert api.get("/api/v1/map/events", params={"country_id": "UKR", "bbox": "20,40,25,45"}).json()["items"] == []
    assert api.get("/api/v1/map/events", params={"country_id": "UKR", "category": "protest"}).json()["items"] == []
    assert api.get("/api/v1/map/events", params={"country_id": "UKR", "region_id": "UKR-322"}).json()["total"] == 0


def test_event_list_detail_and_sources(api):
    d = api.get("/api/v1/events", params={"country_id": "UKR"}).json()
    assert d["total"] == 2 and d["items"][0]["status"] == "corroborated"  # most corroborated first
    assert api.get("/api/v1/events", params={"country_id": "UKR", "status": "reported"}).json()["total"] == 1
    eid = d["items"][0]["id"]
    detail = api.get(f"/api/v1/events/{eid}").json()
    assert detail["provider_records"] == 2 and detail["provider_event_codes"] == ["190", "193"]
    assert "2 independent sources" in detail["status_reason"]
    src = api.get(f"/api/v1/events/{eid}/sources").json()
    assert src["total"] == 2
    titles = {i["url"]: i["title"] for i in src["items"]}
    assert titles == {"https://example.org/a": "Strike on Kyiv", "https://www.example.net/b": None}  # B is a stub: URL only
    assert all(i["role"] == "first_report" for i in src["items"])


def test_events_errors(api):
    assert api.get("/api/v1/events", params={"category": "war"}).status_code == 422
    assert api.get("/api/v1/events", params={"region_id": "UKR-322"}).status_code == 422
    assert api.get("/api/v1/events/00000000-0000-0000-0000-000000000000").status_code == 404
    assert api.get("/api/v1/events/not-a-uuid").status_code == 422
    assert api.get("/api/v1/map/events", params={"country_id": "UKR", "bbox": "30,50,20,40"}).status_code == 422
    assert api.get("/api/v1/map/events", params={"country_id": "XYZ"}).status_code == 404
