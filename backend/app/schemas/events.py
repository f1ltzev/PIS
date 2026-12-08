from datetime import date, datetime

from pydantic import BaseModel

from app.schemas.news import Window


class EventsMeta(BaseModel):
    generated_at: datetime
    window: Window
    source: str = "GDELT 2.0 Events (automatic coding)"
    # Event types and places come from the provider's automatic coding and are not verified by PIS.
    unit: str = "events"


class Geometry(BaseModel):
    type: str = "Point"
    coordinates: tuple[float, float]  # lon, lat


class MapEvent(BaseModel):
    """Compact map feature. `geometry` only for city-level events: at the map city when matched,
    else at the provider's point. Region-level events have no geometry; draw them at the region."""

    id: str
    title: str
    category: str
    event_type: str
    status: str
    location_precision: str
    geometry: Geometry | None
    country_id: str
    region_id: str | None
    city_id: str | None
    location_name: str | None
    n_independent: int
    last_seen_at: datetime


class CountryEventCount(BaseModel):
    id: str
    n: int
    conflict: int
    corroborated: int


class PlanetMapEvents(BaseModel):
    level: str = "planet"
    total: int
    countries: list[CountryEventCount]
    meta: EventsMeta


class CountryMapEvents(BaseModel):
    level: str = "country"
    country_id: str
    region_id: str | None
    total: int
    # Events located only at country level (or at a region the map does not have): counted, never drawn.
    country_only: int
    items: list[MapEvent]
    truncated: bool
    meta: EventsMeta


class EventItem(BaseModel):
    id: str
    title: str
    category: str
    event_type: str
    status: str
    event_date: date
    country_id: str
    region_id: str | None
    city_id: str | None
    location_name: str | None
    location_precision: str
    n_articles: int
    n_independent: int
    first_seen_at: datetime
    last_seen_at: datetime


class EventList(BaseModel):
    total: int
    items: list[EventItem]
    meta: EventsMeta


class EventDetail(EventItem):
    summary: str | None
    cameo_root: str
    actors: list[str]
    n_domains: int
    geometry: Geometry | None
    # Why the status was assigned, from the source counts.
    status_reason: str
    provider: str
    provider_records: int
    provider_event_codes: list[str]


class EventSourceItem(BaseModel):
    article_id: str
    title: str | None  # null until the article's own metadata has been ingested
    url: str
    domain: str | None
    language: str | None
    role: str  # first_report | mention
    seen_at: datetime
    published_at: datetime | None
    provider_confidence: int | None
    # Sources sharing a group carry the same headline (syndicated copies, counted once).
    copy_group: str | None


class EventSources(BaseModel):
    event_id: str
    total: int
    items: list[EventSourceItem]
