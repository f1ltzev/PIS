"""Endpoints for the map: compact, bounded, cached briefly. No article text, no LLM calls."""
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from redis import Redis
from sqlalchemy.orm import Session

from app.core.cache import cached
from app.core.database import get_session
from app.core.redis import get_redis
from app.repositories import news
from app.schemas.news import ArticleList, CountryCoverage, Meta, PlanetCoverage, Window

router = APIRouter(tags=["map"])
CACHE_TTL = 60

CountryId = Annotated[str | None, Query(pattern=r"^[A-Z0-9]{3}$", description="Map country ID (ADM0_A3), e.g. UKR")]
RegionId = Annotated[str | None, Query(pattern=r"^[A-Za-z0-9+?_-]{2,32}$", description="Map region ID, e.g. UKR-285")]
CityId = Annotated[str | None, Query(pattern=r"^[0-9]{1,16}$", description="Map city ID (Natural Earth NE_ID)")]
Hours = Annotated[int, Query(ge=1, le=168, description="Time window, hours back from now")]


def _meta(s: Session, hours: int) -> tuple[Meta, datetime]:
    now = datetime.now(UTC)
    since = now - timedelta(hours=hours)
    return Meta(generated_at=now, window=Window(hours=hours, since=since, until=now, latest_data_at=news.latest_data_at(s))), since


def _check_geo(s: Session, country_id: str | None, region_id: str | None, city_id: str | None) -> None:
    if country_id and not news.country_exists(s, country_id):
        raise HTTPException(404, "unknown country_id")
    if region_id and news.region_country(s, region_id) != country_id:
        raise HTTPException(404, "unknown region_id for this country")
    if city_id and news.city_country(s, city_id) != country_id:
        raise HTTPException(404, "unknown city_id for this country")


@router.get("/map/coverage", response_model=PlanetCoverage | CountryCoverage)
def coverage(
    s: Annotated[Session, Depends(get_session)],
    redis: Annotated[Redis, Depends(get_redis)],
    country_id: CountryId = None,
    region_id: RegionId = None,
    hours: Hours = 24,
):
    """Articles mentioning each place. Without `country_id`: per country. With it: per region of that
    country plus aggregated city-level points (optionally limited to `region_id`)."""
    if region_id and not country_id:
        raise HTTPException(422, "region_id requires country_id")
    _check_geo(s, country_id, region_id, None)

    def compute():
        meta, since = _meta(s, hours)
        if not country_id:
            total, countries = news.planet_counts(s, since)
            return PlanetCoverage(total=total, countries=countries, meta=meta).model_dump(mode="json")
        data = news.country_counts(s, country_id, region_id, since)
        return CountryCoverage(country_id=country_id, region_id=region_id, meta=meta, **data).model_dump(mode="json")

    return cached(redis, f"pis:cov:v1:{country_id}:{region_id}:{hours}", CACHE_TTL, compute)


@router.get("/articles", response_model=ArticleList)
def articles(
    s: Annotated[Session, Depends(get_session)],
    redis: Annotated[Redis, Depends(get_redis)],
    country_id: CountryId = None,
    region_id: RegionId = None,
    city_id: CityId = None,
    hours: Hours = 24,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=1000)] = 0,
):
    """Latest articles mentioning a place (newest first, syndicated copies collapsed). Metadata only."""
    if (region_id or city_id) and not country_id:
        raise HTTPException(422, "region_id and city_id require country_id")
    _check_geo(s, country_id, region_id, city_id)

    def compute():
        meta, since = _meta(s, hours)
        total, items = news.article_list(s, since, country_id, region_id, city_id, limit, offset)
        return ArticleList(total=total, items=items, meta=meta).model_dump(mode="json")

    return cached(redis, f"pis:art:v1:{country_id}:{region_id}:{city_id}:{hours}:{limit}:{offset}", CACHE_TTL, compute)
