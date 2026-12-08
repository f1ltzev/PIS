"""Release A hazard feeds: USGS, GDACS (RSS), NASA EONET. Samples follow the live formats
(checked 2026-12-08); no network is used."""
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.connectors.base import ConnectorError
from app.connectors.hazards.common import FeedHttp
from app.connectors.hazards.eonet import EonetEventConnector
from app.connectors.hazards.gdacs import GdacsAlertConnector, parse_xml
from app.connectors.hazards.usgs import UsgsEarthquakeConnector
from app.core.config import Settings
from app.core.database import get_session
from app.core.redis import get_redis
from app.main import create_app
from app.models import Hazard, IngestionRun
from app.services.hazards import run_hazards
from tests.test_map_api import NoCache

NOW = datetime.now(UTC).replace(microsecond=0)
MS = lambda dt: int(dt.timestamp() * 1000)  # noqa: E731
RFC = lambda dt: dt.strftime("%a, %d %b %Y %H:%M:%S GMT")  # noqa: E731
ISO = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731


def quake(qid="us7000abcd", mag=5.1, status="reviewed", kind="earthquake", updated=None, depth=10.0):
    t = NOW - timedelta(hours=2)
    return {"type": "Feature", "id": qid, "geometry": {"type": "Point", "coordinates": [142.37, 38.3, depth]},
            "properties": {"mag": mag, "place": "80 km E of Ishinomaki, Japan", "time": MS(t), "updated": MS(updated or t + timedelta(minutes=20)),
                           "url": "https://earthquake.usgs.gov/earthquakes/eventpage/" + qid, "status": status, "tsunami": 1,
                           "alert": "yellow", "sig": 400, "net": "us", "sources": ",us,at,", "magType": "mww", "type": kind,
                           "title": f"M {mag} - 80 km E of Ishinomaki, Japan"}}


def usgs_body(*features):
    return json.dumps({"type": "FeatureCollection", "metadata": {"count": len(features)}, "features": list(features)}).encode()


def gdacs_item(etype="TC", eid="1001355", alert="Orange", current="true", iso3="PHL", temporary="false"):
    return f"""<item>
  <title>{alert} alert for tropical cyclone NAME-26</title>
  <link>http://www.gdacs.org/report.aspx?eventtype={etype}&amp;eventid={eid}</link>
  <gdacs:temporary>{temporary}</gdacs:temporary>
  <gdacs:datemodified>{RFC(NOW - timedelta(hours=1))}</gdacs:datemodified>
  <gdacs:iscurrent>{current}</gdacs:iscurrent>
  <gdacs:fromdate>{RFC(NOW - timedelta(days=2))}</gdacs:fromdate>
  <gdacs:todate>{RFC(NOW - timedelta(hours=3))}</gdacs:todate>
  <guid isPermaLink="false">{etype}{eid}</guid>
  <gdacs:bbox>120.5 130.5 10.25 20.75</gdacs:bbox>
  <georss:point>15.5 125.5</georss:point>
  <gdacs:eventtype>{etype}</gdacs:eventtype>
  <gdacs:alertlevel>{alert}</gdacs:alertlevel>
  <gdacs:alertscore>2</gdacs:alertscore>
  <gdacs:eventname>NAME-26</gdacs:eventname>
  <gdacs:eventid>{eid}</gdacs:eventid>
  <gdacs:episodeid>7</gdacs:episodeid>
  <gdacs:severity unit="km/h" value="185.2">Typhoon (maximum wind speed of 185 km/h)</gdacs:severity>
  <gdacs:population unit="Pop74" value="1200000">1.2 million people in Category 1 winds</gdacs:population>
  <gdacs:iso3>{iso3}</gdacs:iso3>
  <gdacs:country>Philippines</gdacs:country>
</item>"""


def gdacs_body(*items):
    return ('<?xml version="1.0" encoding="utf-8"?><rss version="2.0" xmlns:gdacs="http://www.gdacs.org" '
            'xmlns:georss="http://www.georss.org/georss"><channel><title>GDACS</title>' + "".join(items) + "</channel></rss>").encode()


def eonet_event(eid="EONET_100", cat="wildfires", sources=("InciWeb",), closed=None, points=2):
    geo = [{"magnitudeValue": 1200.0 + i, "magnitudeUnit": "acres", "date": ISO(NOW - timedelta(days=points - i)),
            "type": "Point", "coordinates": [-120.5 + i, 38.25]} for i in range(points)]
    return {"id": eid, "title": "Creek Fire, California", "closed": closed, "categories": [{"id": cat, "title": cat}],
            "sources": [{"id": s, "url": f"https://example.gov/{s}"} for s in sources], "geometry": geo}


def eonet_body(*events):
    return json.dumps({"title": "EONET Events", "events": list(events)}).encode()


class Feeds:
    """Serves the three feeds from bodies the test can change between runs."""

    def __init__(self):
        self.bodies = {"usgs": usgs_body(quake()), "gdacs": gdacs_body(gdacs_item()), "eonet": eonet_body(eonet_event())}
        self.fail = set()

    def handler(self, request: httpx.Request):
        host = request.url.host
        name = "usgs" if "usgs" in host else "gdacs" if "gdacs" in host else "eonet"
        if name in self.fail:
            return httpx.Response(503)
        return httpx.Response(200, content=self.bodies[name])

    def http(self):
        settings = Settings(hazard_max_attempts=1)
        return settings, FeedHttp(settings, transport=httpx.MockTransport(self.handler), sleep=lambda s: None)


def records(connector_cls, body, **kw):
    feeds = Feeds()
    settings, http = feeds.http()
    name = connector_cls.provider
    feeds.bodies[name] = body
    [batch] = list(connector_cls(settings, http, **kw).fetch_updates())
    return batch


# --- parsing --------------------------------------------------------------------------------------

def test_usgs_parsing():
    batch = records(UsgsEarthquakeConnector, usgs_body(quake(), quake("x2", status="automatic"), quake("blast", kind="quarry blast"),
                                                       {"id": "bad", "properties": {"time": "x"}, "geometry": None}))
    assert (batch.fetched, batch.rejected, len(batch.records)) == (4, 1, 2)
    r = {x.provider_event_id: x for x in batch.records}
    q = r["us7000abcd"]
    assert (q.hazard_type, q.source_class, q.evidence_status, q.location_precision) == (
        "earthquake", "official_measurement", "officially_confirmed", "approximate_point")
    assert (q.lon, q.lat, q.magnitude, q.magnitude_unit, q.alert_level) == (142.37, 38.3, 5.1, "magnitude (mww)", "yellow")
    assert q.measurements["depth_km"] == 10.0 and q.measurements["tsunami_flag"] is True
    assert q.ended_at == q.started_at and [s["id"] for s in q.sources] == ["us", "at"]
    assert r["x2"].evidence_status == "reported"


def test_gdacs_parsing():
    batch = records(GdacsAlertConnector, gdacs_body(gdacs_item(), gdacs_item("WF", "5", "Green", current="false", iso3="XXX"),
                                                    gdacs_item("EQ", "9", "Red", temporary="true")), countries={"PHL"})
    r = {x.provider_event_id: x for x in batch.records}
    tc = r["TC1001355"]
    assert (tc.hazard_type, tc.source_class, tc.evidence_status, tc.alert_level) == ("tropical_cyclone", "official_alert", "officially_confirmed", "orange")
    assert (tc.lon, tc.lat) == (125.5, 15.5) and tc.bbox == [120.5, 10.25, 130.5, 20.75]  # georss is "lat lon"
    assert tc.location_precision == "regional_area" and tc.ended_at is None and tc.country_id == "PHL"
    assert (tc.magnitude, tc.magnitude_unit) == (185.2, "km/h") and tc.url.startswith("https://www.gdacs.org/")
    wf = r["WF5"]
    assert wf.ended_at is not None and wf.country_id is None and wf.measurements["iso3"] == ["XXX"]
    eq = r["EQ9"]
    assert eq.location_precision == "approximate_point" and eq.evidence_status == "reported"  # temporary alert
    assert eq.ended_at == eq.started_at  # an earthquake is instantaneous even while the alert is current


def test_gdacs_rejects_dtd():
    with pytest.raises(ConnectorError):
        parse_xml(b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa">]><rss><channel/></rss>')


def test_eonet_parsing():
    batch = records(EonetEventConnector, eonet_body(eonet_event(), eonet_event("EONET_2", sources=("InciWeb", "IRWIN")),
                                                    eonet_event("EONET_ice", cat="seaLakeIce"),
                                                    eonet_event("EONET_3", closed=ISO(NOW - timedelta(hours=5)))))
    r = {x.provider_event_id: x for x in batch.records}
    assert set(r) == {"EONET_100", "EONET_2", "EONET_3"}
    e = r["EONET_100"]
    assert (e.hazard_type, e.source_class, e.evidence_status) == ("wildfire", "official_record", "reported")
    assert (e.lon, e.lat, e.magnitude, e.magnitude_unit) == (-119.5, 38.25, 1201.0, "acres")  # latest track point
    assert e.started_at < e.source_updated_at and e.ended_at is None and e.measurements["track_points"] == 2
    assert r["EONET_2"].evidence_status == "corroborated" and r["EONET_3"].ended_at is not None


# --- persistence ----------------------------------------------------------------------------------

@pytest.fixture
def hazard_db(sessions):
    with sessions() as s, s.begin():
        s.execute(text("TRUNCATE hazards"))
        s.execute(text("INSERT INTO geo_countries VALUES ('PHL', 'Philippines', '{RP}') ON CONFLICT DO NOTHING"))
    return sessions


def test_ingestion_is_idempotent_and_tracks_revisions(hazard_db):
    feeds = Feeds()
    settings, http = feeds.http()
    first = {x.provider: x for x in run_hazards(hazard_db, settings, http=http)}
    assert {p: (x.status, x.inserted) for p, x in first.items()} == {"usgs": ("succeeded", 1), "gdacs": ("succeeded", 1), "eonet": ("succeeded", 1)}
    again = {x.provider: x for x in run_hazards(hazard_db, settings, http=http)}
    assert {p: (x.inserted, x.updated, x.duplicates) for p, x in again.items()} == {p: (0, 0, 1) for p in again}

    feeds.bodies["usgs"] = usgs_body(quake(mag=5.3, updated=NOW))  # the agency revised the magnitude
    [rev] = run_hazards(hazard_db, settings, ["usgs"], http=http)
    assert (rev.inserted, rev.updated) == (0, 1)
    with hazard_db() as s:
        assert s.scalar(select(func.count()).select_from(Hazard)) == 3
        q = s.scalars(select(Hazard).where(Hazard.provider == "usgs")).one()
        assert q.magnitude == 5.3 and q.last_activity_at == NOW
        assert s.scalars(select(Hazard.country_id).where(Hazard.provider == "gdacs")).one() == "PHL"


def test_one_failing_feed_does_not_stop_the_others(hazard_db):
    feeds = Feeds()
    feeds.fail.add("gdacs")
    settings, http = feeds.http()
    out = {x.provider: x.status for x in run_hazards(hazard_db, settings, http=http)}
    assert out == {"usgs": "succeeded", "gdacs": "failed", "eonet": "succeeded"}
    with hazard_db() as s:
        assert s.scalars(select(IngestionRun.error_message).where(IngestionRun.provider == "gdacs")).one()


# --- API ------------------------------------------------------------------------------------------

@pytest.fixture
def hazard_api(hazard_db):
    feeds = Feeds()
    feeds.bodies["usgs"] = usgs_body(quake(), quake("old", updated=NOW - timedelta(days=3)) | {})
    settings, http = feeds.http()
    run_hazards(hazard_db, settings, http=http)
    with hazard_db() as s, s.begin():  # an earthquake that ended three days ago
        s.execute(text("UPDATE hazards SET started_at = :t, ended_at = :t, source_updated_at = :t, last_activity_at = :t "
                       "WHERE provider_event_id = 'old'"), {"t": NOW - timedelta(days=3)})
    app = create_app()

    def session_override():
        with hazard_db() as s:
            yield s

    app.dependency_overrides[get_session] = session_override
    app.dependency_overrides[get_redis] = NoCache
    with TestClient(app) as client:
        yield client


def test_map_hazards(hazard_api):
    d = hazard_api.get("/api/v1/map/hazards", params={"hours": 24}).json()
    assert d["total"] == 3 and not d["truncated"]
    assert [i["alert_level"] for i in d["items"]][:2] == ["orange", "yellow"]  # most severe first
    ids = {i["provider"]: i for i in d["items"]}
    assert ids["gdacs"]["active"] is True and ids["usgs"]["active"] is False
    assert ids["eonet"]["geometry"] == {"type": "Point", "coordinates": [-119.5, 38.25]}
    assert hazard_api.get("/api/v1/map/hazards", params={"hours": 168}).json()["total"] == 4
    only = hazard_api.get("/api/v1/map/hazards", params={"type": "wildfire"}).json()
    assert [i["hazard_type"] for i in only["items"]] == ["wildfire"]
    boxed = hazard_api.get("/api/v1/map/hazards", params={"bbox": "100,0,150,50"}).json()
    assert {i["provider"] for i in boxed["items"]} == {"usgs", "gdacs"}
    assert hazard_api.get("/api/v1/map/hazards", params={"type": "meteor"}).status_code == 422


def test_hazard_detail(hazard_api):
    items = hazard_api.get("/api/v1/map/hazards").json()["items"]
    tc = next(i for i in items if i["provider"] == "gdacs")
    d = hazard_api.get(f"/api/v1/hazards/{tc['id']}").json()
    assert d["provider_event_type"] == "TC" and d["measurements"]["severity_text"].startswith("Typhoon")
    assert d["bbox"] == [120.5, 10.25, 130.5, 20.75] and d["country_id"] == "PHL"
    assert d["attribution"].startswith("Alerts: GDACS") and d["source_name"] == "GDACS disaster alerts"
    assert "raw" not in d
    assert hazard_api.get("/api/v1/hazards/00000000-0000-0000-0000-000000000000").status_code == 404
