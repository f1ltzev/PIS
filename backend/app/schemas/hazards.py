from datetime import datetime

from pydantic import BaseModel

from app.schemas.events import Geometry
from app.schemas.news import Window


class HazardsMeta(BaseModel):
    generated_at: datetime
    window: Window
    sources: list[str]
    unit: str = "hazard records"


class MapHazard(BaseModel):
    id: str
    provider: str
    hazard_type: str
    source_class: str
    evidence_status: str
    alert_level: str | None
    title: str
    magnitude: float | None
    magnitude_unit: str | None
    location_precision: str
    geometry: Geometry
    started_at: datetime
    last_activity_at: datetime
    active: bool


class MapHazards(BaseModel):
    meta: HazardsMeta
    total: int
    truncated: bool
    latest_at: datetime | None
    items: list[MapHazard]


class HazardSource(BaseModel):
    id: str
    url: str


class HazardDetail(BaseModel):
    id: str
    provider: str
    provider_event_id: str
    hazard_type: str
    provider_event_type: str
    source_class: str
    evidence_status: str
    title: str
    url: str | None
    started_at: datetime
    ended_at: datetime | None
    source_updated_at: datetime | None
    last_activity_at: datetime
    active: bool
    geometry: Geometry | None
    bbox: list[float] | None
    location_precision: str
    location_name: str | None
    country_id: str | None
    alert_level: str | None
    magnitude: float | None
    magnitude_unit: str | None
    measurements: dict
    sources: list[HazardSource]
    n_sources: int
    first_seen_at: datetime
    last_seen_at: datetime
    # From the source registry: who issued it and how to credit it.
    source_name: str | None
    attribution: str | None
    terms_url: str | None
    known_reporting_gaps: str | None
