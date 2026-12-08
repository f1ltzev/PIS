"""GDACS disaster alerts from the official RSS feed (https://www.gdacs.org/xml/rss.xml).

The JSON API (gdacsapi) is documented but timed out repeatedly when this connector was
written; the RSS feed carries the same event fields in the `gdacs:` namespace and answers fast.

Each item is an official alert: event type, alert level (green/orange/red, a model estimate of
humanitarian impact, not a damage report), period, centroid, area box, affected country.
"""
from datetime import datetime
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET

from app.connectors.base import ConnectorError
from app.connectors.hazards.common import HazardRecord, SnapshotConnector, https, valid_point

NS = {"gdacs": "http://www.gdacs.org", "georss": "http://www.georss.org/georss"}
TYPES = {"EQ": "earthquake", "TC": "tropical_cyclone", "FL": "flood", "VO": "volcanic_activity", "DR": "drought",
         "WF": "wildfire", "TS": "tsunami"}
POINT_TYPES = {"EQ", "VO"}  # a centroid is meaningful; for the others it stands for an area
ALERTS = {"green", "orange", "red"}


def parse_xml(body: bytes) -> ET.Element:
    # The standard parser does not fetch external entities, but entity expansion can still blow
    # up memory: a feed never needs a DTD, so refuse any.
    head = body[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in body.lower():
        raise ConnectorError("feed contains a DTD or entity declaration")
    try:
        return ET.fromstring(body)
    except ET.ParseError as exc:
        raise ConnectorError("feed is not valid XML") from exc


def _date(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        return parsedate_to_datetime(text.strip())
    except (TypeError, ValueError):
        return None


def _text(item: ET.Element, tag: str) -> str | None:
    el = item.find(tag, NS)
    return el.text.strip() if el is not None and el.text and el.text.strip() else None


class GdacsAlertConnector(SnapshotConnector):
    provider = "gdacs"
    feed = "alerts"

    def __init__(self, settings, http, countries: set[str] | None = None):
        super().__init__(settings, http)
        self.countries = countries  # map country IDs; ISO3 codes outside it are kept as names only

    def download(self) -> list[ET.Element]:
        root = parse_xml(self.http.get(self.settings.gdacs_rss_url))
        items = root.findall("./channel/item")
        if root.find("./channel") is None:
            raise ConnectorError("GDACS feed has no channel")
        return items

    def normalize(self, item: ET.Element) -> HazardRecord | None:
        etype = _text(item, "gdacs:eventtype")
        eid = _text(item, "gdacs:eventid")
        started = _date(_text(item, "gdacs:fromdate"))
        if not etype or not eid or started is None:
            raise ValueError("item without event type, id or start")
        point = None
        if (pt := _text(item, "georss:point")) and len(parts := pt.split()) == 2:
            point = valid_point(parts[1], parts[0])  # georss is "lat lon"
        bbox = None
        if (bb := _text(item, "gdacs:bbox")) and len(parts := bb.split()) == 4:
            try:
                min_lon, max_lon, min_lat, max_lat = (float(x) for x in parts)
                if valid_point(min_lon, min_lat) and valid_point(max_lon, max_lat):
                    bbox = [round(min_lon, 4), round(min_lat, 4), round(max_lon, 4), round(max_lat, 4)]
            except ValueError:
                bbox = None
        current = (_text(item, "gdacs:iscurrent") or "").lower() == "true"
        ended = None if current else _date(_text(item, "gdacs:todate"))
        if etype == "EQ":  # instantaneous; GDACS keeps the alert "current" for days
            ended = started
        if ended is not None and ended < started:
            ended = started
        alert = (_text(item, "gdacs:alertlevel") or "").lower()
        sev = item.find("gdacs:severity", NS)
        pop = item.find("gdacs:population", NS)
        iso3 = [c.strip().upper() for c in (_text(item, "gdacs:iso3") or "").replace(";", ",").split(",") if c.strip()]
        country = next((c for c in iso3 if self.countries is None or c in self.countries), None)
        try:
            magnitude = float(sev.get("value")) if sev is not None and sev.get("value") else None
        except ValueError:
            magnitude = None
        measurements = {
            "severity_text": sev.text.strip() if sev is not None and sev.text else None,
            "population_text": pop.text.strip() if pop is not None and pop.text else None,
            "alert_score": _text(item, "gdacs:alertscore"),
            "episode_id": _text(item, "gdacs:episodeid"),
            "episode_alert_level": (_text(item, "gdacs:episodealertlevel") or "").lower() or None,
            "calculation_type": _text(item, "gdacs:calculationtype"),
            "iso3": iso3 or None,
            "cap_url": https(_text(item, "gdacs:cap")),
            "issuing_authority": "GDACS",
        }
        temporary = (_text(item, "gdacs:temporary") or "").lower() == "true"
        return HazardRecord(
            provider=self.provider,
            provider_event_id=f"{etype}{eid}",
            hazard_type=TYPES.get(etype, "other_hazard"),
            provider_event_type=etype,
            source_class="official_alert",
            evidence_status="reported" if temporary else "officially_confirmed",
            title=(_text(item, "title") or f"GDACS {etype} {eid}")[:300],
            url=https(_text(item, "link")),
            started_at=started,
            ended_at=ended,
            source_updated_at=_date(_text(item, "gdacs:datemodified")),
            lon=point[0] if point else None, lat=point[1] if point else None,
            bbox=bbox,
            location_precision=("approximate_point" if etype in POINT_TYPES else "regional_area") if point else "unknown",
            location_name=_text(item, "gdacs:country") or _text(item, "gdacs:eventname"),
            country_id=country,
            alert_level=alert if alert in ALERTS else None,
            magnitude=magnitude,
            magnitude_unit=(sev.get("unit") or None) if sev is not None else None,
            measurements={k: v for k, v in measurements.items() if v is not None},
            sources=[{"id": "GDACS", "url": https(_text(item, "link")) or ""}],
            raw={"guid": _text(item, "guid"), "eventname": _text(item, "gdacs:eventname"), "version": _text(item, "gdacs:version"),
                 "iscurrent": current, "temporary": temporary},
        )
