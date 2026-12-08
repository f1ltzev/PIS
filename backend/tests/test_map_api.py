"""Map API end to end: ingest synthetic GKG rows, resolve places, query /map/coverage and /articles."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.connectors.gdelt.client import GdeltHttp
from app.connectors.gdelt.connector import GdeltGkgConnector
from app.core.config import Settings
from app.core.database import get_session
from app.core.redis import get_redis
from app.main import create_app
from app.services.geo_processing import resolve_pending
from app.services.ingestion import run_ingestion
from tests.fake_gdelt import BASE, FakeGdelt

KYIV = "4#Kyiv, Kyyiv, Misto, Ukraine#UP#UP12#0#50.45#30.52#-1044367#10"
UKRAINE = "1#Ukraine#UP#UP##49#32#UP#20"
LVIV = "4#Lviv, L'vivs'ka Oblast', Ukraine#UP#UP15#0#49.84#24.03#-1047131#30"


class NoCache:
    def get(self, key):
        return None

    def set(self, *a, **kw):
        return None


@pytest.fixture
def api(sessions, gkg_row):
    with sessions() as s, s.begin():
        s.execute(text("TRUNCATE geo_countries, geo_regions, geo_cities CASCADE"))
        s.execute(text("INSERT INTO geo_countries VALUES ('UKR', 'Ukraine', '{UP}'), ('POL', 'Poland', '{PL}')"))
        s.execute(text("INSERT INTO geo_regions VALUES ('UKR-4826', 'UKR', 'Kyiv', '{UP12}'), ('UKR-322', 'UKR', 'Lviv', '{UP15}')"))
        s.execute(text("INSERT INTO geo_cities VALUES ('1159151495', 'UKR', 'UKR-4826', '{Kyiv,Kiev}', 50.4353, 30.5147)"))
    fake = FakeGdelt("20261208070000")
    rows = [
        gkg_row(1, title="Same headline", locations=KYIV),
        gkg_row(2, title="Same headline", url="https://example.net/copy", locations=KYIV),  # syndicated copy
        gkg_row(3, title="Country only", locations=UKRAINE),
        gkg_row(4, title="Lviv story", locations=LVIV),
        gkg_row(5, title="Nowhere"),
    ]
    from datetime import UTC, datetime
    slot = datetime.now(UTC).strftime("%Y%m%d%H") + "0000"  # recent, inside the default 24 h window
    fake.latest = slot
    fake.add(slot, [r.replace("20261208070000", slot) for r in rows])
    settings = Settings(gdelt_base_url=BASE)
    run_ingestion(sessions, GdeltGkgConnector(settings, GdeltHttp(settings, transport=fake.transport(), sleep=lambda s: None), "english"))
    stats = resolve_pending(sessions)
    assert stats.articles == 5 and stats.city == 2

    app = create_app()

    def session_override():
        with sessions() as s:
            yield s

    app.dependency_overrides[get_session] = session_override
    app.dependency_overrides[get_redis] = NoCache
    with TestClient(app) as client:
        yield client


def test_planet_coverage(api):
    d = api.get("/api/v1/map/coverage").json()
    assert d["level"] == "planet" and d["countries"] == [{"id": "UKR", "n": 4}]
    assert d["meta"]["unit"] == "articles_mentioning"


def test_country_coverage(api):
    d = api.get("/api/v1/map/coverage", params={"country_id": "UKR"}).json()
    assert d["total"] == 4 and d["country_only"] == 1
    assert {r["id"]: r["n"] for r in d["regions"]} == {"UKR-4826": 2, "UKR-322": 1}
    kyiv = next(p for p in d["points"] if p["city_id"] == "1159151495")
    assert kyiv["n"] == 2 and kyiv["matched"] and (kyiv["lon"], kyiv["lat"]) == (30.5147, 50.4353)  # on the map city
    lviv = next(p for p in d["points"] if p["city_id"] is None)
    assert not lviv["matched"] and lviv["region_id"] == "UKR-322"


def test_articles_collapse_copies(api):
    d = api.get("/api/v1/articles", params={"country_id": "UKR", "city_id": "1159151495"}).json()
    assert d["total"] == 1 and len(d["items"]) == 1
    item = d["items"][0]
    assert item["title"] == "Same headline" and item["copies"] == 1 and item["precision"] == "city"
    assert item["published_at"] is None and item["url"].startswith("https://")


def test_articles_region_and_paging(api):
    d = api.get("/api/v1/articles", params={"country_id": "UKR", "limit": 1}).json()
    assert d["total"] == 3 and len(d["items"]) == 1  # 4 articles, 2 are copies of one headline
    page2 = api.get("/api/v1/articles", params={"country_id": "UKR", "limit": 1, "offset": 1}).json()
    assert page2["items"][0]["id"] != d["items"][0]["id"]


@pytest.mark.parametrize(("params", "status"), [
    ({"country_id": "XXX"}, 404),
    ({"country_id": "ukr"}, 422),
    ({"region_id": "UKR-4826"}, 422),
    ({"country_id": "POL", "region_id": "UKR-4826"}, 404),
    ({"hours": 0}, 422),
    ({"hours": 169}, 422),
])
def test_validation(api, params, status):
    assert api.get("/api/v1/map/coverage", params=params).status_code == status


def test_article_limit_bounded(api):
    assert api.get("/api/v1/articles", params={"limit": 51}).status_code == 422
