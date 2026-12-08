"""Natural hazards from official feeds: compact map features and record details."""
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from redis import Redis
from sqlalchemy.orm import Session

from app.api.routes.events import Bbox, _bbox, _csv
from app.api.routes.map import CACHE_TTL, Hours
from app.core.cache import cached
from app.core.database import get_session
from app.core.redis import get_redis
from app.repositories import hazard_queries as q
from app.schemas.hazards import HazardDetail, MapHazards
from app.services.taxonomy import HAZARD_TYPES
from app.sources.registry import BY_FEED, MANIFEST

router = APIRouter(tags=["hazards"])
HazardTypes = Annotated[str | None, Query(pattern=r"^[a-z_,]{1,300}$", description=f"Comma-separated: {', '.join(HAZARD_TYPES)}")]
HAZARD_SOURCES = [s.display_name for s in MANIFEST if s.provider in ("usgs", "gdacs", "eonet")]


@router.get("/map/hazards", response_model=MapHazards)
def map_hazards(s: Annotated[Session, Depends(get_session)], redis: Annotated[Redis, Depends(get_redis)],
                hours: Hours = 24, type: HazardTypes = None, bbox: Bbox = None,
                limit: Annotated[int, Query(ge=1, le=q.MAX_MAP_ITEMS)] = q.MAX_MAP_ITEMS):
    """Hazard points active in the window (ongoing ones always), most severe alert first."""
    types = _csv(type, HAZARD_TYPES, "type")
    box = _bbox(bbox)
    key = f"pis:hz:v1:{hours}:{','.join(types or [])}:{bbox or ''}:{limit}"

    def compute():
        now = datetime.now(UTC)
        since = now - timedelta(hours=hours)
        total, items, latest = q.map_hazards(s, since, types, box, limit)
        window = {"hours": hours, "since": since, "until": now, "latest_data_at": latest}
        return {"meta": {"generated_at": now, "window": window, "sources": HAZARD_SOURCES},
                "total": total, "truncated": total > len(items), "latest_at": latest, "items": items}

    return cached(redis, key, CACHE_TTL, compute)


@router.get("/hazards/{hazard_id}", response_model=HazardDetail)
def hazard(hazard_id: uuid.UUID, s: Annotated[Session, Depends(get_session)]):
    d = q.hazard_detail(s, hazard_id)
    if d is None:
        raise HTTPException(404, "hazard not found")
    feed = {"usgs": "earthquakes", "gdacs": "alerts", "eonet": "events"}.get(d["provider"])
    spec = BY_FEED.get((d["provider"], feed))
    d.update(source_name=spec.display_name if spec else None, attribution=spec.attribution_text if spec else None,
             terms_url=spec.terms_url if spec else None, known_reporting_gaps=spec.known_reporting_gaps if spec else None)
    return d
