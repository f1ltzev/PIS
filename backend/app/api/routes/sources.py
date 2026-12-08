"""GET /sources: every registered source with its class, terms and freshness (plan v1.1, section 24)."""
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from redis import Redis
from sqlalchemy.orm import Session

from app.core.cache import cached
from app.core.database import get_session
from app.core.redis import get_redis
from app.schemas.sources import SourceList
from app.sources.registry import source_health

router = APIRouter(tags=["sources"])


@router.get("/sources", response_model=SourceList)
def sources(s: Annotated[Session, Depends(get_session)], redis: Annotated[Redis, Depends(get_redis)]):
    """Freshness is `fresh | delayed | stale | unavailable | unknown`, against each source's own
    thresholds; disabled sources (e.g. needing a key nobody configured) are `unknown`."""
    def compute():
        now = datetime.now(UTC)
        return {"generated_at": now, "items": source_health(s, now)}

    return cached(redis, "pis:src:v1", 30, compute)
