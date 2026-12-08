"""Read queries for events: map features, lists, details and sources. Bounded and indexed."""
import uuid
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

MAX_MAP_ITEMS = 300
_POINT = """CASE WHEN e.location_precision = 'city' THEN coalesce(c.lon, ST_X(e.geom)) END AS lon,
            CASE WHEN e.location_precision = 'city' THEN coalesce(c.lat, ST_Y(e.geom)) END AS lat"""
_ITEM_COLS = """e.id::text AS id, e.title, e.category, e.event_type, e.status, e.event_date, e.country_id, e.region_id, e.city_id,
                e.location_name, e.location_precision, e.n_articles, e.n_independent, e.first_seen_at, e.last_seen_at"""


def status_reason(status: str, n_articles: int, n_domains: int, n_independent: int) -> str:
    copies = f"; {n_domains - n_independent} site(s) carried a copy of the same headline" if n_domains > n_independent else ""
    if status == "corroborated":
        return f"Reported by {n_independent} independent sources ({n_articles} articles on {n_domains} sites{copies})."
    if status == "reported":
        if n_articles == 0:
            return "No source article linked yet."
        if n_domains == 1:
            return f"Only one site reports it ({n_articles} article(s)); corroboration needs two independent sources."
        return (f"Reported on {n_domains} sites, but as copies of one headline: one independent source; "
                "corroboration needs two.")
    return f"Status set to {status}."


def _filters(country_id: str | None, region_id: str | None, city_id: str | None, categories: list[str] | None,
             statuses: list[str] | None) -> tuple[str, dict]:
    where, p = ["e.last_seen_at >= :since"], {}
    if country_id:
        where.append("e.country_id = :c")
        p["c"] = country_id
    if region_id:
        where.append("e.region_id = :r")
        p["r"] = region_id
    if city_id:
        where.append("e.city_id = :ci")
        p["ci"] = city_id
    if categories:
        where.append("e.category = ANY(:cats)")
        p["cats"] = categories
    if statuses:
        where.append("e.status = ANY(:sts)")
        p["sts"] = statuses
    return " AND ".join(where), p


def latest_event_at(s: Session) -> datetime | None:
    return s.scalar(text("SELECT max(last_seen_at) FROM events"))


def planet_events(s: Session, since: datetime, categories: list[str] | None) -> tuple[int, list[dict]]:
    where, p = _filters(None, None, None, categories, None)
    p["since"] = since
    rows = s.execute(text(f"""
        SELECT e.country_id AS id, count(*) AS n,
               count(*) FILTER (WHERE e.category = 'conflict') AS conflict,
               count(*) FILTER (WHERE e.status = 'corroborated') AS corroborated
        FROM events e WHERE {where} GROUP BY e.country_id ORDER BY n DESC"""), p).mappings().all()
    return sum(r["n"] for r in rows), [dict(r) for r in rows]


def country_events(s: Session, since: datetime, country_id: str, region_id: str | None, categories: list[str] | None,
                   bbox: tuple[float, float, float, float] | None, limit: int) -> dict:
    where, p = _filters(country_id, region_id, None, categories, None)
    p.update(since=since, lim=limit + 1)
    total, placed = s.execute(text(f"""
        SELECT count(*), count(*) FILTER (WHERE e.location_precision = 'city' OR (e.location_precision = 'admin1' AND e.region_id IS NOT NULL))
        FROM events e WHERE {where}"""), p).one()
    # Drawable events only: city-level (a point) and region-level with a known map region.
    draw = "(e.location_precision = 'city' OR (e.location_precision = 'admin1' AND e.region_id IS NOT NULL))"
    if bbox:
        draw = "(e.location_precision = 'city' AND e.geom && ST_MakeEnvelope(:x0, :y0, :x1, :y1, 4326))"
        p.update(x0=bbox[0], y0=bbox[1], x1=bbox[2], y1=bbox[3])
    rows = s.execute(text(f"""
        SELECT e.id::text AS id, e.title, e.category, e.event_type, e.status, e.location_precision,
               e.country_id, e.region_id, e.city_id, e.location_name, e.n_independent, e.last_seen_at, {_POINT}
        FROM events e LEFT JOIN geo_cities c ON c.id = e.city_id
        WHERE {where} AND {draw}
        ORDER BY e.n_independent DESC, e.last_seen_at DESC, e.id LIMIT :lim"""), p).mappings().all()
    items = []
    for r in rows[:limit]:
        d = dict(r)
        lon, lat = d.pop("lon"), d.pop("lat")
        d["geometry"] = {"type": "Point", "coordinates": (lon, lat)} if lon is not None else None
        items.append(d)
    return {"total": total, "country_only": total - placed, "items": items, "truncated": len(rows) > limit}


def event_list(s: Session, since: datetime, country_id: str | None, region_id: str | None, city_id: str | None,
               categories: list[str] | None, statuses: list[str] | None, limit: int, offset: int) -> tuple[int, list[dict]]:
    where, p = _filters(country_id, region_id, city_id, categories, statuses)
    p.update(since=since, lim=limit, off=offset)
    total = s.scalar(text(f"SELECT count(*) FROM events e WHERE {where}"), p)
    rows = s.execute(text(f"""
        SELECT {_ITEM_COLS} FROM events e WHERE {where}
        ORDER BY e.n_independent DESC, e.last_seen_at DESC, e.id LIMIT :lim OFFSET :off"""), p).mappings().all()
    return total or 0, [dict(r) for r in rows]


def event_detail(s: Session, event_id: uuid.UUID) -> dict | None:
    r = s.execute(text(f"""
        SELECT {_ITEM_COLS}, e.summary, e.cameo_root, e.actors, e.n_domains, {_POINT},
               (SELECT count(*) FROM provider_events pe WHERE pe.event_id = e.id) AS provider_records,
               (SELECT array_agg(DISTINCT pe.event_code) FROM provider_events pe WHERE pe.event_id = e.id) AS codes,
               (SELECT min(pe.provider) FROM provider_events pe WHERE pe.event_id = e.id) AS provider
        FROM events e LEFT JOIN geo_cities c ON c.id = e.city_id WHERE e.id = :id"""), {"id": event_id}).mappings().first()
    if not r:
        return None
    d = dict(r)
    lon, lat = d.pop("lon"), d.pop("lat")
    d["geometry"] = {"type": "Point", "coordinates": (lon, lat)} if lon is not None else None
    d["provider_event_codes"] = sorted(d.pop("codes") or [])
    d["provider"] = d["provider"] or "gdelt"
    d["status_reason"] = status_reason(d["status"], d["n_articles"], d["n_domains"], d["n_independent"])
    return d


def event_sources(s: Session, event_id: uuid.UUID, limit: int) -> tuple[int, list[dict]]:
    total = s.scalar(text("SELECT count(*) FROM event_sources WHERE event_id = :id"), {"id": event_id})
    rows = s.execute(text("""
        SELECT a.id::text AS article_id, a.title, a.url, src.domain, a.language, es.source_role AS role,
               es.first_seen_at AS seen_at, a.published_at, es.provider_confidence,
               CASE WHEN a.content_hash IS NOT NULL
                     AND count(*) OVER (PARTITION BY a.content_hash) > 1 THEN left(a.content_hash, 8) END AS copy_group
        FROM event_sources es JOIN articles a ON a.id = es.article_id LEFT JOIN sources src ON src.id = a.source_id
        WHERE es.event_id = :id
        ORDER BY es.source_role = 'first_report' DESC, es.first_seen_at, a.id LIMIT :lim"""), {"id": event_id, "lim": limit}).mappings().all()
    return total or 0, [dict(r) for r in rows]
