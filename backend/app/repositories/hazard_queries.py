"""Read side of hazards: compact map features and one record's detail."""
import uuid
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

MAX_MAP_ITEMS = 500
# Ongoing records (no end yet) are shown whatever the window; finished ones when they overlap it.
_WINDOW = "(h.ended_at IS NULL OR h.last_activity_at >= :since)"
_ACTIVE = "(h.ended_at IS NULL OR h.ended_at >= now() - interval '1 hour')"
_ORDER = ("CASE h.alert_level WHEN 'red' THEN 0 WHEN 'orange' THEN 1 WHEN 'yellow' THEN 2 WHEN 'green' THEN 3 ELSE 4 END, "
          "h.last_activity_at DESC")


def map_hazards(s: Session, since: datetime, types: list[str] | None, bbox: tuple[float, float, float, float] | None,
                limit: int) -> tuple[int, list[dict], datetime | None]:
    where = [_WINDOW, "h.geom IS NOT NULL"]
    params: dict = {"since": since, "limit": min(limit, MAX_MAP_ITEMS)}
    if types:
        where.append("h.hazard_type = ANY(:types)")
        params["types"] = types
    if bbox:
        where.append("h.geom && ST_MakeEnvelope(:x0, :y0, :x1, :y1, 4326)")
        params.update(x0=bbox[0], y0=bbox[1], x1=bbox[2], y1=bbox[3])
    cond = " AND ".join(where)
    total, latest = s.execute(text(f"SELECT count(*), max(h.last_activity_at) FROM hazards h WHERE {cond}"), params).one()
    rows = s.execute(text(f"""
        SELECT h.id::text AS id, h.provider, h.hazard_type, h.source_class, h.evidence_status, h.alert_level, h.title,
               h.magnitude, h.magnitude_unit, h.location_precision, h.started_at, h.last_activity_at,
               {_ACTIVE} AS active, round(ST_X(h.geom)::numeric, 4)::float AS lon, round(ST_Y(h.geom)::numeric, 4)::float AS lat
        FROM hazards h WHERE {cond} ORDER BY {_ORDER} LIMIT :limit"""), params).mappings().all()
    items = [{**{k: v for k, v in r.items() if k not in ("lon", "lat")},
              "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]}} for r in rows]
    return total, items, latest


def hazard_detail(s: Session, hazard_id: uuid.UUID) -> dict | None:
    r = s.execute(text(f"""
        SELECT h.*, h.id::text AS id, {_ACTIVE} AS active,
               CASE WHEN h.geom IS NULL THEN NULL ELSE ST_X(h.geom) END AS lon,
               CASE WHEN h.geom IS NULL THEN NULL ELSE ST_Y(h.geom) END AS lat
        FROM hazards h WHERE h.id = :id"""), {"id": hazard_id}).mappings().one_or_none()
    if r is None:
        return None
    d = {k: v for k, v in r.items() if k not in ("geom", "raw", "lon", "lat", "created_at", "updated_at")}
    d["geometry"] = {"type": "Point", "coordinates": [round(r["lon"], 4), round(r["lat"], 4)]} if r["lon"] is not None else None
    return d
