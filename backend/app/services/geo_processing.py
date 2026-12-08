"""Processing stage: match the place mentions of newly ingested articles to the map's geography.

Runs after ingestion, in bounded batches. Each batch writes its article_locations rows and
marks the articles as resolved in one transaction, so it can be stopped and rerun at any point.
"""
import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.models import Article, ArticleLocation
from app.services.geo_resolver import GeoIndex

log = logging.getLogger(__name__)


@dataclass
class ResolveStats:
    articles: int = 0
    mentions: int = 0
    country: int = 0
    region: int = 0
    city: int = 0
    points: int = 0

    def add(self, other: "ResolveStats") -> None:
        for k in vars(self):
            setattr(self, k, getattr(self, k) + getattr(other, k))


def _resolve_batch(session: Session, index: GeoIndex, batch: int) -> ResolveStats:
    rows = session.execute(
        select(Article.id, Article.raw_metadata, Article.provider_seen_at)
        .where(Article.geo_resolved_at.is_(None))
        .order_by(Article.provider_seen_at)
        .limit(batch)
        .with_for_update(skip_locked=True)
    ).all()
    stats = ResolveStats(articles=len(rows))
    values = []
    for art_id, meta, seen in rows:
        for i, loc in enumerate((meta or {}).get("locations") or []):
            r = index.resolve(loc)
            stats.mentions += 1
            stats.country += r.country_id is not None
            stats.region += r.region_id is not None
            stats.city += r.city_id is not None
            stats.points += r.point is not None
            values.append({
                "article_id": art_id, "idx": i, "precision": r.precision, "name": (r.name or "")[:300] or None,
                "fips_country": r.fips_country, "fips_adm1": r.fips_adm1, "country_id": r.country_id,
                "region_id": r.region_id, "city_id": r.city_id, "seen_at": seen,
                "geom": f"SRID=4326;POINT({r.point[0]} {r.point[1]})" if r.point else None,
            })
    for i in range(0, len(values), 1000):
        session.execute(insert(ArticleLocation).values(values[i : i + 1000]).on_conflict_do_nothing())
    if rows:
        session.execute(update(Article).where(Article.id.in_([r[0] for r in rows])).values(geo_resolved_at=datetime.now(UTC)))
    return stats


def resolve_pending(sessions: sessionmaker[Session], batch: int = 2000, max_batches: int | None = None) -> ResolveStats:
    with sessions() as s:
        index = GeoIndex.load(s)
    total = ResolveStats()
    n = 0
    while max_batches is None or n < max_batches:
        with sessions() as s, s.begin():
            stats = _resolve_batch(s, index, batch)
        if not stats.articles:
            break
        total.add(stats)
        n += 1
    log.info("geo resolution", extra=vars(total))
    return total
