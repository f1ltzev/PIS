"""Shared pieces of the hazard connectors (USGS, GDACS, EONET): the normalized record, a small
HTTP client with bounded retries and size limits, and the snapshot-feed connector base.

These feeds return their whole current list on every request, so a run is one batch; the
persister upserts by (provider, provider_event_id), which makes reruns idempotent.
"""
import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from app.connectors.base import Batch, BaseConnector, ConnectorError
from app.core.config import Settings

log = logging.getLogger(__name__)
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_BYTES = 16 << 20


@dataclass(slots=True)
class HazardRecord:
    provider: str
    provider_event_id: str
    hazard_type: str
    provider_event_type: str
    source_class: str
    evidence_status: str
    title: str
    started_at: datetime
    location_precision: str
    url: str | None = None
    ended_at: datetime | None = None
    source_updated_at: datetime | None = None
    lon: float | None = None
    lat: float | None = None
    bbox: list[float] | None = None
    location_name: str | None = None
    country_id: str | None = None
    alert_level: str | None = None
    magnitude: float | None = None
    magnitude_unit: str | None = None
    measurements: dict[str, Any] = field(default_factory=dict)
    sources: list[dict[str, str]] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def last_activity_at(self) -> datetime:
        return max(t for t in (self.started_at, self.ended_at, self.source_updated_at) if t is not None)


def valid_point(lon: Any, lat: Any) -> tuple[float, float] | None:
    try:
        lon, lat = float(lon), float(lat)
    except (TypeError, ValueError):
        return None
    if -180 <= lon <= 180 and -90 <= lat <= 90:
        return lon, lat
    return None


def https(url: str | None) -> str | None:
    if not url or not url.startswith(("http://", "https://")):
        return None
    return "https://" + url[len("http://"):] if url.startswith("http://") else url


class FeedHttp:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.attempts = settings.hazard_max_attempts
        self.sleep = sleep
        self.client = httpx.Client(timeout=httpx.Timeout(settings.hazard_timeout_s, connect=10.0),
                                   headers={"User-Agent": settings.http_user_agent}, follow_redirects=True,
                                   transport=transport)

    def close(self) -> None:
        self.client.close()

    def get(self, url: str, params: dict | None = None) -> bytes:
        last = "no attempt"
        for attempt in range(1, self.attempts + 1):
            delay = 2**attempt
            try:
                with self.client.stream("GET", url, params=params) as r:
                    if r.status_code in RETRY_STATUS:
                        last = f"HTTP {r.status_code}"
                    elif r.status_code >= 400:
                        raise ConnectorError(f"HTTP {r.status_code} for {url}")
                    else:
                        buf = bytearray()
                        for chunk in r.iter_bytes():
                            buf += chunk
                            if len(buf) > MAX_BYTES:
                                raise ConnectorError(f"response larger than {MAX_BYTES} bytes: {url}")
                        return bytes(buf)
            except httpx.TransportError as exc:
                last = type(exc).__name__
            if attempt < self.attempts:
                log.warning("hazard feed retry", extra={"url": url, "attempt": attempt, "reason": last})
                self.sleep(min(delay, 30))
        raise ConnectorError(f"{url}: gave up after {self.attempts} attempts ({last})")


class SnapshotConnector(BaseConnector):
    """One request, one batch. Subclasses implement `download` and `normalize`."""

    source_type = "official_feed"
    license_policy = "open_attribution"

    def __init__(self, settings: Settings, http: FeedHttp):
        self.settings = settings
        self.http = http

    def download(self) -> list[Any]:
        raise NotImplementedError

    def fetch_updates(self, checkpoint: str | None = None) -> Iterator[Batch]:
        retrieved = datetime.now(UTC)
        items = self.download()
        records, rejected = [], 0
        for item in items:
            try:
                rec = self.normalize(item)
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                log.warning("hazard record rejected", extra={"provider": self.provider, "error": type(exc).__name__})
                rec = None
                rejected += 1
            if rec is not None:
                records.append(rec)
        # Several items can describe one provider event (e.g. episodes): keep the latest.
        latest: dict[str, HazardRecord] = {}
        for r in records:
            prev = latest.get(r.provider_event_id)
            if prev is None or r.last_activity_at >= prev.last_activity_at:
                latest[r.provider_event_id] = r
        cursor = max((r.last_activity_at for r in latest.values()), default=retrieved)
        yield Batch(cursor=cursor.isoformat(timespec="seconds"), records=list(latest.values()), fetched=len(items),
                    rejected=rejected, retrieved_at=retrieved)
