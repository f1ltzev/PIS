"""POST /research/query: retrieval, plus an opt-in AI summary of the retrieved evidence.

No connector call and no free-form SQL; the model never sees anything but the evidence set."""
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from redis import Redis
from sqlalchemy.orm import Session

from app.api.routes.map import _check_geo
from app.core.config import get_settings
from app.core.database import get_session
from app.core.redis import get_redis
from app.llm import LLMClient, get_llm
from app.schemas.research import ResearchRequest, ResearchResponse
from app.services import research as r
from app.services import synthesis

router = APIRouter(tags=["research"])


@router.post("/research/query", response_model=ResearchResponse)
def research_query(body: ResearchRequest, request: Request, s: Annotated[Session, Depends(get_session)],
                   redis: Annotated[Redis, Depends(get_redis)], llm: Annotated[LLMClient | None, Depends(get_llm)]):
    """Stored articles and events relevant to a short query, for a geography and time range,
    with source links and an honest list of limitations. With `synthesize: true`, also a short
    AI answer whose every finding cites the evidence."""
    g = body.geography
    if g.type == "country":
        _check_geo(s, g.id, None, None)
    elif g.type == "region":
        _check_geo(s, g.country_id, g.id, None)
    elif g.type == "city":
        if not g.id.isdigit():
            raise HTTPException(422, "city id must be numeric")
        _check_geo(s, g.country_id, None, g.id)

    parsed = r.parse_query(body.query)
    now = datetime.now(UTC)
    since = now - timedelta(hours=r.TIME_RANGES[body.time_range])
    n_art, articles = r.search_articles(s, parsed, g.type, g.id, since, body.limit)
    n_ev, events = r.search_events(s, parsed, g.type, g.id, since, body.limit)
    earliest, latest = r.data_bounds(s)
    lims = r.limitations(parsed, n_art, n_ev, since, earliest)

    syn = {"status": "not_requested", "answer": None, "findings": [], "uncertainty": None, "missing": None, "info": None}
    if body.synthesize:
        settings = get_settings()
        language = body.language or ("ru" if parsed.cyrillic else "en")
        scope = f"{g.type} {g.id or ''} ({g.country_id or 'world'}), {body.time_range.replace('_', ' ')}".replace("  ", " ")
        syn = synthesis.synthesize(s, redis, llm, query=parsed.text, scope=scope, language=language,
                                   articles=articles, events=events,
                                   max_tokens=settings.llm_max_tokens, cache_ttl=settings.llm_cache_ttl_s)
    lims += r.ai_limitations(syn["status"], (syn["info"] or {}).get("dropped_findings", 0))
    return ResearchResponse(
        request_id=getattr(request.state, "request_id", None),
        generated_at=now,
        query=parsed.text,
        parsed={"terms": parsed.terms, "categories": parsed.categories},
        geography=g,
        time_range=body.time_range,
        coverage={"since": since, "until": now, "data_from": earliest, "data_until": latest},
        related_event_ids=[e["id"] for e in events],
        evidence={"articles": articles, "articles_total": n_art, "events": events, "events_total": n_ev},
        answer=syn["answer"],
        answer_status=syn["status"],
        findings=syn["findings"],
        uncertainty=syn["uncertainty"],
        missing=syn["missing"],
        synthesis=syn["info"],
        limitations=lims,
    )
