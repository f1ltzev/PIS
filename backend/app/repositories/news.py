"""Read queries for the map: aggregated mention counts and article lists, bounded and indexed."""
from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import Article, GeoCity, GeoCountry, GeoRegion

MAX_POINTS = 300


def latest_data_at(s: Session) -> datetime | None:
    return s.scalar(select(func.max(Article.provider_seen_at)))


def country_exists(s: Session, country_id: str) -> bool:
    return s.get(GeoCountry, country_id) is not None


def region_country(s: Session, region_id: str) -> str | None:
    r = s.get(GeoRegion, region_id)
    return r.country_id if r else None


def city_country(s: Session, city_id: str) -> str | None:
    c = s.get(GeoCity, city_id)
    return c.country_id if c else None


def planet_counts(s: Session, since: datetime) -> tuple[int, list[dict]]:
    rows = s.execute(text("""
        SELECT country_id AS id, count(DISTINCT article_id) AS n
        FROM article_locations
        WHERE seen_at >= :since AND country_id IS NOT NULL
        GROUP BY country_id ORDER BY n DESC"""), {"since": since}).mappings().all()
    total = s.scalar(text("SELECT count(DISTINCT article_id) FROM article_locations WHERE seen_at >= :since AND country_id IS NOT NULL"),
                     {"since": since})
    return total or 0, [dict(r) for r in rows]


def country_counts(s: Session, country_id: str, region_id: str | None, since: datetime) -> dict:
    p = {"c": country_id, "r": region_id, "since": since, "lim": MAX_POINTS + 1}
    total, with_region = s.execute(text("""
        SELECT count(DISTINCT article_id), count(DISTINCT article_id) FILTER (WHERE region_id IS NOT NULL)
        FROM article_locations WHERE country_id = :c AND seen_at >= :since"""), p).one()
    regions = s.execute(text("""
        SELECT region_id AS id, count(DISTINCT article_id) AS n
        FROM article_locations WHERE country_id = :c AND seen_at >= :since AND region_id IS NOT NULL
        GROUP BY region_id ORDER BY n DESC"""), p).mappings().all()
    # City-level mentions only. Matched cities sit on the map city; others on the provider's point.
    points = s.execute(text(f"""
        SELECT l.city_id, max(l.region_id) AS region_id, min(l.name) AS name,
               coalesce(max(c.lon), avg(ST_X(l.geom))) AS lon, coalesce(max(c.lat), avg(ST_Y(l.geom))) AS lat,
               count(DISTINCT l.article_id) AS n, l.city_id IS NOT NULL AS matched
        FROM article_locations l LEFT JOIN geo_cities c ON c.id = l.city_id
        WHERE l.country_id = :c AND l.seen_at >= :since AND l.geom IS NOT NULL
          {"AND l.region_id = :r" if region_id else ""}
        GROUP BY l.city_id, CASE WHEN l.city_id IS NULL THEN l.name END
        ORDER BY n DESC LIMIT :lim"""), p).mappings().all()
    return {
        "total": total, "country_only": total - with_region,
        "regions": [dict(r) for r in regions],
        "points": [dict(r) for r in points[:MAX_POINTS]], "points_truncated": len(points) > MAX_POINTS,
    }


def article_list(s: Session, since: datetime, country_id: str | None, region_id: str | None, city_id: str | None,
                 limit: int, offset: int) -> tuple[int, list[dict]]:
    if city_id:
        where, key = "city_id = :g", city_id
    elif region_id:
        where, key = "region_id = :g", region_id
    elif country_id:
        where, key = "country_id = :g", country_id
    else:
        where, key = "country_id IS NOT NULL", None
    p = {"g": key, "since": since, "lim": limit, "off": offset}
    # One row per headline: syndicated copies (same title hash) collapse into the newest one.
    sql = f"""
        WITH m AS (
            SELECT article_id, max(seen_at) AS seen,
                   (array_agg(DISTINCT name) FILTER (WHERE name IS NOT NULL))[1:3] AS places,
                   CASE WHEN bool_or(precision = 'city') THEN 'city' WHEN bool_or(precision = 'admin1') THEN 'admin1' ELSE 'country' END AS precision
            FROM article_locations WHERE {where} AND seen_at >= :since
            GROUP BY article_id
        ), g AS (
            SELECT a.id, a.title, a.url, a.language, a.published_at, a.source_id, m.seen, m.places, m.precision,
                   count(*) OVER w AS copies, row_number() OVER (w ORDER BY m.seen DESC, a.id) AS rn
            FROM m JOIN articles a ON a.id = m.article_id
            WINDOW w AS (PARTITION BY coalesce(a.content_hash, a.id::text))
        )
        SELECT g.id::text AS id, g.title, g.url, s.domain, g.language, g.seen AS seen_at, g.published_at,
               g.copies - 1 AS copies, coalesce(g.places, '{{}}') AS places, g.precision, count(*) OVER () AS total
        FROM g LEFT JOIN sources s ON s.id = g.source_id
        WHERE g.rn = 1
        ORDER BY g.seen DESC, g.id
        LIMIT :lim OFFSET :off"""
    rows = [dict(r) for r in s.execute(text(sql), p).mappings().all()]
    total = rows[0].pop("total") if rows else 0
    for r in rows[1:]:
        r.pop("total")
    if not rows and offset:
        total = s.scalar(text(f"SELECT count(*) FROM (SELECT 1 FROM article_locations WHERE {where} AND seen_at >= :since GROUP BY article_id) x"), p)
    return total, rows
