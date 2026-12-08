from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.services.taxonomy import FRESHNESS_STATES  # noqa: F401 - documented values of `freshness`


class SourceStatus(BaseModel):
    source_id: str
    display_name: str
    provider: str
    feed: str
    source_class: str
    provider_type: str
    enabled: bool
    freshness: Literal["fresh", "delayed", "stale", "unavailable", "unknown"]
    last_success_at: datetime | None
    last_failure_at: datetime | None
    last_run_failed: bool
    polling_interval_s: int
    delayed_after_s: int
    stale_after_s: int
    access_method: str
    authentication_type: str
    supported_categories: list[str]
    coverage_geographies: list[str]
    documentation_url: str | None
    terms_url: str | None
    license_name: str | None
    attribution_text: str | None
    known_reporting_gaps: str | None
    notes: str | None


class SourceList(BaseModel):
    generated_at: datetime
    items: list[SourceStatus]
