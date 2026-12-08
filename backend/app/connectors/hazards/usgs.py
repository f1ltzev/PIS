"""USGS real-time earthquake feed (GeoJSON summary, M2.5+ for the past day).

https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php

Each feature is a measurement: epicentre (an approximate point), magnitude with its scale,
depth in km. `status` is `automatic` (preliminary, revised later) or `reviewed` (checked by a
seismologist). Man-made events in the feed (quarry blasts, explosions) are not hazards.
"""
import json
from datetime import UTC, datetime
from typing import Any

from app.connectors.base import ConnectorError
from app.connectors.hazards.common import HazardRecord, SnapshotConnector, https, valid_point

NOT_HAZARDS = {"quarry blast", "explosion", "mining explosion", "chemical explosion", "nuclear explosion",
               "rock burst", "sonic boom", "acoustic noise", "other event"}
STATUS = {"reviewed": "officially_confirmed", "automatic": "reported", "deleted": "retracted"}
PAGER = {"green", "yellow", "orange", "red"}


def _ms(v: Any) -> datetime | None:
    return datetime.fromtimestamp(v / 1000, UTC) if isinstance(v, int | float) else None


class UsgsEarthquakeConnector(SnapshotConnector):
    provider = "usgs"
    feed = "earthquakes"

    def download(self) -> list[dict]:
        try:
            data = json.loads(self.http.get(self.settings.usgs_feed_url))
        except ValueError as exc:
            raise ConnectorError("USGS feed is not valid JSON") from exc
        if not isinstance(data, dict) or not isinstance(data.get("features"), list):
            raise ConnectorError("USGS feed has no feature list")
        return data["features"]

    def normalize(self, f: dict) -> HazardRecord | None:
        p = f["properties"]
        kind = (p.get("type") or "earthquake").lower()
        if kind in NOT_HAZARDS:
            return None
        coords = (f.get("geometry") or {}).get("coordinates") or []
        point = valid_point(*coords[:2]) if len(coords) >= 2 else None
        started = _ms(p.get("time"))
        if not f.get("id") or started is None or point is None:
            raise ValueError("feature without id, time or position")
        mag = p.get("mag")
        alert = (p.get("alert") or "").lower() or None
        measurements = {
            "mag_type": p.get("magType"),
            "depth_km": coords[2] if len(coords) > 2 and isinstance(coords[2], int | float) else None,
            "review_status": p.get("status"),
            "tsunami_flag": bool(p.get("tsunami")),
            "felt_reports": p.get("felt"),
            "cdi": p.get("cdi"),
            "mmi": p.get("mmi"),
            "pager_alert": alert,
            "significance": p.get("sig"),
            "network": p.get("net"),
            "azimuthal_gap_deg": p.get("gap"),
        }
        return HazardRecord(
            provider=self.provider,
            provider_event_id=str(f["id"]),
            hazard_type="earthquake" if kind == "earthquake" else "other_hazard",
            provider_event_type=kind,
            source_class="official_measurement",
            evidence_status=STATUS.get(p.get("status") or "", "reported"),
            title=str(p.get("title") or f"M {mag} earthquake")[:300],
            url=https(p.get("url")),
            started_at=started,
            ended_at=started,
            source_updated_at=_ms(p.get("updated")),
            lon=point[0], lat=point[1],
            location_precision="approximate_point",
            location_name=(p.get("place") or None),
            alert_level=alert if alert in PAGER else None,
            magnitude=float(mag) if isinstance(mag, int | float) else None,
            magnitude_unit=f"magnitude ({p.get('magType')})" if p.get("magType") else "magnitude",
            measurements={k: v for k, v in measurements.items() if v is not None},
            sources=[{"id": s, "url": ""} for s in (p.get("sources") or "").strip(",").split(",") if s],
            raw={"properties": {k: p.get(k) for k in ("mag", "place", "time", "updated", "status", "type", "net", "code", "ids", "magType")},
                 "coordinates": coords[:3]},
        )
