"""NASA EONET v3 natural events (https://eonet.gsfc.nasa.gov/docs/v3).

A curated catalogue: each event has categories, a track of dated geometries (points, or
polygons for some), optional magnitudes with units, and the agencies it was taken from. Not an
alert feed; events may be added late. Sea ice and water colour are not hazards in PIS.
"""
import json
from datetime import datetime
from typing import Any

from app.connectors.base import ConnectorError
from app.connectors.hazards.common import HazardRecord, SnapshotConnector, https, valid_point

CATEGORIES = {"wildfires": "wildfire", "severeStorms": "severe_storm", "volcanoes": "volcanic_activity",
              "floods": "flood", "drought": "drought", "dustHaze": "dust_storm", "landslides": "landslide",
              "earthquakes": "earthquake", "snow": "extreme_cold", "manmade": "industrial_accident",
              "tempExtremes": "other_hazard"}
SKIP = {"seaLakeIce", "waterColor"}
MAX_TRACK = 50


def _date(v: Any) -> datetime | None:
    if not isinstance(v, str):
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None


def _point(g: dict) -> tuple[float, float] | None:
    c = g.get("coordinates")
    if g.get("type") == "Point" and isinstance(c, list) and len(c) >= 2:
        return valid_point(c[0], c[1])
    if g.get("type") == "Polygon" and isinstance(c, list) and c and isinstance(c[0], list) and c[0]:
        ring = [p for p in c[0] if isinstance(p, list) and len(p) >= 2]
        if ring:
            return valid_point(sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring))
    return None


class EonetEventConnector(SnapshotConnector):
    provider = "eonet"
    feed = "events"

    def download(self) -> list[dict]:
        try:
            data = json.loads(self.http.get(self.settings.eonet_events_url))
        except ValueError as exc:
            raise ConnectorError("EONET response is not valid JSON") from exc
        if not isinstance(data, dict) or not isinstance(data.get("events"), list):
            raise ConnectorError("EONET response has no event list")
        return data["events"]

    def normalize(self, e: dict) -> HazardRecord | None:
        cats = [c.get("id") for c in e.get("categories") or [] if isinstance(c, dict)]
        if not cats or all(c in SKIP for c in cats):
            return None
        cat = next(c for c in cats if c not in SKIP)
        track = sorted((g for g in e.get("geometry") or [] if isinstance(g, dict) and _date(g.get("date"))),
                       key=lambda g: _date(g["date"]))
        if not e.get("id") or not track:
            raise ValueError("event without id or dated geometry")
        last = track[-1]
        point = _point(last)
        started, updated = _date(track[0]["date"]), _date(last["date"])
        closed = _date(e.get("closed"))
        ended = max(closed, started) if closed else None
        sources = [{"id": str(s.get("id")), "url": https(s.get("url")) or ""} for s in e.get("sources") or [] if isinstance(s, dict)]
        n_agencies = len({s["id"] for s in sources})
        mag = last.get("magnitudeValue")
        return HazardRecord(
            provider=self.provider,
            provider_event_id=str(e["id"]),
            hazard_type=CATEGORIES.get(cat, "other_hazard"),
            provider_event_type=cat,
            source_class="official_record",
            evidence_status="corroborated" if n_agencies >= 2 else "reported",
            title=str(e.get("title") or e["id"])[:300],
            url=https(f"https://eonet.gsfc.nasa.gov/api/v3/events/{e['id']}"),
            started_at=started,
            ended_at=ended,
            source_updated_at=updated,
            lon=point[0] if point else None, lat=point[1] if point else None,
            location_precision="approximate_point" if point else "unknown",
            location_name=str(e.get("title") or "") or None,
            magnitude=float(mag) if isinstance(mag, int | float) else None,
            magnitude_unit=last.get("magnitudeUnit") or None,
            measurements={"track_points": len(track), "categories": cats,
                          "track": [[*(_point(g) or (None, None)), g["date"]] for g in track[-MAX_TRACK:]]},
            sources=sources,
            raw={"id": e["id"], "title": e.get("title"), "closed": e.get("closed"), "categories": cats},
        )
