"""GDELT 2.0 Events and Mentions files → event records and their article mentions.

Every 15 minutes GDELT publishes an Events export (one row per coded event, 61 columns) and a
Mentions file (one row per article that mentions an event, including events from earlier slots).

Kept: event types in app.services.taxonomy, coded from the lead of the article (IsRootEvent=1:
GDELT's own advice for reducing noise), with an action location, and not more than
MAX_EVENT_AGE_DAYS before the slot (older dates are retrospective references, not new events).
"""
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from app.connectors.base import Batch, BaseConnector
from app.connectors.gdelt.client import GdeltHttp
from app.connectors.gdelt.gkg import split_rows
from app.connectors.gdelt.slots import SLOT, parse_lastupdate, parse_slot, slot_range
from app.core.config import Settings
from app.services.taxonomy import event_type

log = logging.getLogger(__name__)

EXPORT_SUFFIX, MENTIONS_SUFFIX = ".export.CSV.zip", ".mentions.CSV.zip"
N_EVENT_COLS, N_MENTION_COLS = 61, 16
MAX_EVENT_AGE_DAYS = 7
# Events export, GDELT 2.0 event codebook.
E_ID, E_DATE = 0, 1
E_A1_NAME, E_A1_COUNTRY, E_A2_NAME, E_A2_COUNTRY = 6, 7, 16, 17
E_IS_ROOT, E_CODE, E_ROOT, E_QUAD, E_GOLDSTEIN = 25, 26, 28, 29, 30
E_MENTIONS, E_SOURCES, E_ARTICLES, E_TONE = 31, 32, 33, 34
E_GEO_TYPE, E_GEO_NAME, E_GEO_FIPS, E_GEO_ADM1, E_GEO_LAT, E_GEO_LON, E_GEO_FEATURE = 51, 52, 53, 54, 56, 57, 58
E_ADDED, E_URL = 59, 60
# Mentions file.
M_EVENT, M_TIME, M_TYPE, M_SOURCE, M_URL, M_CONFIDENCE = 0, 2, 3, 4, 5, 11
WEB_MENTION = "1"
# ActionGeo_Type → precision. 1 = country (centroid only), 2/5 = first-order division, 3/4 = city/landmark.
GEO_PRECISION = {"1": "country", "2": "admin1", "5": "admin1", "3": "city", "4": "city"}


@dataclass(frozen=True, slots=True)
class EventRecord:
    provider_event_id: str
    seen_at: datetime
    event_date: date
    event_code: str
    cameo_root: str
    is_root: bool
    quad_class: int | None
    goldstein: float | None
    num_mentions: int | None
    num_sources: int | None
    num_articles: int | None
    avg_tone: float | None
    actor1_name: str | None
    actor1_country: str | None
    actor2_name: str | None
    actor2_country: str | None
    geo_type: int
    precision: str
    geo_name: str | None
    geo_fips: str | None
    geo_adm1: str | None
    geo_feature_id: str | None
    lat: float | None
    lon: float | None
    source_url: str | None


@dataclass(frozen=True, slots=True)
class MentionRecord:
    provider_event_id: str
    seen_at: datetime
    source_name: str | None
    url: str
    confidence: int | None


def _num(v: str, cast=float):
    try:
        return cast(v)
    except ValueError:
        return None


def _ts(v: str) -> datetime | None:
    try:
        return datetime.strptime(v, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None


def parse_event(row: list[str]) -> EventRecord | None:
    """One export row → EventRecord, or None if it is malformed or out of scope (see module docstring)."""
    if len(row) != N_EVENT_COLS or not row[E_ID] or not event_type(row[E_ROOT]) or row[E_IS_ROOT] != "1":
        return None
    precision = GEO_PRECISION.get(row[E_GEO_TYPE])
    seen = _ts(row[E_ADDED])
    try:
        day = datetime.strptime(row[E_DATE], "%Y%m%d").date()
    except ValueError:
        return None
    if not precision or not seen or not row[E_GEO_FIPS] or day < seen.date() - timedelta(days=MAX_EVENT_AGE_DAYS) or day > seen.date():
        return None
    lat, lon = _num(row[E_GEO_LAT]), _num(row[E_GEO_LON])
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat, lon) == (0.0, 0.0):
        lat = lon = None
    return EventRecord(
        provider_event_id=row[E_ID], seen_at=seen, event_date=day, event_code=row[E_CODE][:4], cameo_root=row[E_ROOT],
        is_root=True, quad_class=_num(row[E_QUAD], int), goldstein=_num(row[E_GOLDSTEIN]),
        num_mentions=_num(row[E_MENTIONS], int), num_sources=_num(row[E_SOURCES], int), num_articles=_num(row[E_ARTICLES], int),
        avg_tone=_num(row[E_TONE]),
        actor1_name=row[E_A1_NAME][:200] or None, actor1_country=row[E_A1_COUNTRY][:3] or None,
        actor2_name=row[E_A2_NAME][:200] or None, actor2_country=row[E_A2_COUNTRY][:3] or None,
        geo_type=int(row[E_GEO_TYPE]), precision=precision, geo_name=row[E_GEO_NAME][:300] or None,
        geo_fips=row[E_GEO_FIPS][:4], geo_adm1=row[E_GEO_ADM1][:16] or None, geo_feature_id=row[E_GEO_FEATURE][:32] or None,
        lat=lat, lon=lon, source_url=row[E_URL][:4000] or None,
    )


def parse_mention(row: list[str]) -> MentionRecord | None:
    """Web mentions only; other mention types (citations, archives) have no article URL."""
    if len(row) < N_MENTION_COLS or row[M_TYPE] != WEB_MENTION or not row[M_EVENT] or not row[M_URL].startswith(("http://", "https://")):
        return None
    seen = _ts(row[M_TIME])
    if not seen:
        return None
    return MentionRecord(row[M_EVENT], seen, row[M_SOURCE].strip().lower()[:255] or None, row[M_URL][:4000], _num(row[M_CONFIDENCE], int))


class GdeltEventsConnector(BaseConnector):
    """One batch per 15-minute slot: its event records followed by its mentions.

    Same slot selection, limits and integrity checks as the GKG connector.
    """

    provider = "gdelt"
    feed = "events"

    def __init__(self, settings: Settings, http: GdeltHttp, *, initial_slots: int = 1, max_slots: int | None = None,
                 start: str | None = None, end: str | None = None):
        self.s, self.http = settings, http
        self.initial_slots = max(1, initial_slots)
        self.max_slots = max_slots or settings.gdelt_max_slots_per_run
        self.start = parse_slot(start) if start else None
        self.end = parse_slot(end) if end else None

    def plan(self, checkpoint: str | None) -> tuple[list[str], str, dict[str, str]]:
        listing = self.http.get_text(f"{self.s.gdelt_base_url}/lastupdate.txt")
        latest, _, md5_export = parse_lastupdate(listing, EXPORT_SUFFIX)
        _, _, md5_mentions = parse_lastupdate(listing, MENTIONS_SUFFIX)
        last = parse_slot(latest)
        if self.start:
            first, last = self.start, min(self.end or last, last)
        elif checkpoint:
            first = parse_slot(checkpoint) + SLOT
        else:
            first = last - SLOT * (self.initial_slots - 1)
        slots = slot_range(first, last)
        if len(slots) > self.max_slots:
            log.info("gdelt backlog", extra={"feed": self.feed, "pending_slots": len(slots), "this_run": self.max_slots})
        return slots[: self.max_slots], latest, {EXPORT_SUFFIX: md5_export, MENTIONS_SUFFIX: md5_mentions}

    def fetch_updates(self, checkpoint: str | None = None) -> Iterator[Batch]:
        slots, latest, md5 = self.plan(checkpoint)
        base = self.s.gdelt_base_url
        for slot in slots:
            export = self.http.get_zipped_csv(f"{base}/{slot}{EXPORT_SUFFIX}", md5[EXPORT_SUFFIX] if slot == latest else None)
            mentions = self.http.get_zipped_csv(f"{base}/{slot}{MENTIONS_SUFFIX}", md5[MENTIONS_SUFFIX] if slot == latest else None)
            retrieved = datetime.now(UTC)
            if export is None:
                log.warning("gdelt slot missing", extra={"feed": self.feed, "slot": slot})
                yield Batch(cursor=slot, records=[], missing=True, retrieved_at=retrieved)
                continue
            erows = split_rows(export)
            mrows = split_rows(mentions) if mentions else []
            events = [e for e in map(parse_event, erows) if e]
            found = [m for m in map(parse_mention, mrows) if m]
            yield Batch(cursor=slot, records=[*events, *found], fetched=len(erows) + len(mrows),
                        rejected=len(erows) - len(events) + len(mrows) - len(found), retrieved_at=retrieved)

    def normalize(self, record: list[str]) -> EventRecord | None:
        return parse_event(record)
