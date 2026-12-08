"""Canonical events: map features, lists, details with the reason for their status, and sources."""
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from redis import Redis
from sqlalchemy.orm import Session

from app.api.routes.map import CACHE_TTL, CityId, CountryId, Hours, RegionId, _check_geo
from app.core.cache import cached
from app.core.database import get_session
from app.core.redis import get_redis
from app.models import Event
from app.repositories import event_queries as q
from app.schemas.events import (CountryMapEvents, EventDetail, EventList, EventSources, EventsMeta, PlanetMapEvents)
from app.schemas.news import Window
from app.services.taxonomy import CATEGORIES, EVIDENCE_STATES

router = APIRouter(tags=["events"])

Categories = Annotated[str | None, Query(pattern=r"^[a-z,]{1,80}$", description=f"Comma-separated: {', '.join(CATEGORIES)}")]
Statuses = Annotated[str | None, Query(pattern=r"^[a-z_,]{1,100}$", description=f"Comma-separated: {', '.join(EVIDENCE_STATES)}")]
Bbox = Annotated[str | None, Query(pattern=r"^-?[0-9.]+,-?[0-9.]+,-?[0-9.]+,-?[0-9.]+$", description="minLon,minLat,maxLon,maxLat (WGS84)")]


def _csv(value: str | None, allowed: tuple[str, ...], name: str) -> list[str] | None:
    if not value:
        return None
    items = sorted({v for v in value.split(",") if v})
    bad = [v for v in items if v not in allowed]
    if bad:
        raise HTTPException(422, f"unknown {name}: {', '.join(bad)}")
    return items or None


def _bbox(value: str | None) -> tuple[float, float, float, float] | None:
    if not value:
        return None
    x0, y0, x1, y1 = (float(v) for v in value.split(","))
    if not (-180 <= x0 < x1 <= 180 and -90 <= y0 < y1 <= 90):
        raise HTTPException(422, "bbox must be minLon,minLat,maxLon,maxLat within WGS84 bounds")
    return x0, y0, x1, y1


def _meta(s: Session, hours: int) -> tuple[EventsMeta, datetime]:
    now = datetime.now(UTC)
    since = now - timedelta(hours=hours)
    return EventsMeta(generated_at=now, window=Window(hours=hours, since=since, until=now, latest_data_at=q.latest_event_at(s))), since


@router.get("/map/events", response_model=PlanetMapEvents | CountryMapEvents)
def map_events(
    s: Annotated[Session, Depends(get_session)],
    redis: Annotated[Redis, Depends(get_redis)],
    country_id: CountryId = None,
    region_id: RegionId = None,
    category: Categories = None,
    bbox: Bbox = None,
    zoom: Annotated[float | None, Query(ge=0, le=64, description="Accepted for clients; results do not depend on it")] = None,
    hours: Hours = 24,
    limit: Annotated[int, Query(ge=1, le=500)] = q.MAX_MAP_ITEMS,
):
    """Compact event features for the map. Without `country_id`: counts per country. With it: drawable
    events (city points; region-level events by region), most corroborated first, at most `limit`.
    `bbox` keeps only city points inside it."""
    if region_id and not country_id:
        raise HTTPException(422, "region_id requires country_id")
    if bbox and not country_id:
        raise HTTPException(422, "bbox requires country_id")
    _check_geo(s, country_id, region_id, None)
    cats = _csv(category, CATEGORIES, "category")
    box = _bbox(bbox)

    def compute():
        meta, since = _meta(s, hours)
        if not country_id:
            total, countries = q.planet_events(s, since, cats)
            return PlanetMapEvents(total=total, countries=countries, meta=meta).model_dump(mode="json")
        data = q.country_events(s, since, country_id, region_id, cats, box, limit)
        return CountryMapEvents(country_id=country_id, region_id=region_id, meta=meta, **data).model_dump(mode="json")

    key = f"pis:mev:v1:{country_id}:{region_id}:{','.join(cats or [])}:{box}:{hours}:{limit}"
    return cached(redis, key, CACHE_TTL, compute)


@router.get("/events", response_model=EventList)
def events(
    s: Annotated[Session, Depends(get_session)],
    redis: Annotated[Redis, Depends(get_redis)],
    country_id: CountryId = None,
    region_id: RegionId = None,
    city_id: CityId = None,
    category: Categories = None,
    status: Statuses = None,
    hours: Hours = 24,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=1000)] = 0,
):
    """Events last reported in the window, most corroborated first."""
    if (region_id or city_id) and not country_id:
        raise HTTPException(422, "region_id and city_id require country_id")
    _check_geo(s, country_id, region_id, city_id)
    cats = _csv(category, CATEGORIES, "category")
    sts = _csv(status, EVIDENCE_STATES, "status")

    def compute():
        meta, since = _meta(s, hours)
        total, items = q.event_list(s, since, country_id, region_id, city_id, cats, sts, limit, offset)
        return EventList(total=total, items=items, meta=meta).model_dump(mode="json")

    key = f"pis:evl:v1:{country_id}:{region_id}:{city_id}:{','.join(cats or [])}:{','.join(sts or [])}:{hours}:{limit}:{offset}"
    return cached(redis, key, CACHE_TTL, compute)


@router.get("/events/{event_id}", response_model=EventDetail)
def event(event_id: uuid.UUID, s: Annotated[Session, Depends(get_session)]):
    d = q.event_detail(s, event_id)
    if not d:
        raise HTTPException(404, "event not found")
    return d


@router.get("/events/{event_id}/sources", response_model=EventSources)
def sources(event_id: uuid.UUID, s: Annotated[Session, Depends(get_session)],
            limit: Annotated[int, Query(ge=1, le=100)] = 50):
    """Articles that report the event: the provider's source article first, then later mentions. Metadata only."""
    if s.get(Event, event_id) is None:
        raise HTTPException(404, "event not found")
    total, items = q.event_sources(s, event_id, limit)
    return EventSources(event_id=str(event_id), total=total, items=items)
