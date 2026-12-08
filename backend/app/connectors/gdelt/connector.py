import logging
from collections.abc import Iterator
from datetime import UTC, datetime

from app.connectors.base import Batch, BaseConnector, NormalizedArticle
from app.connectors.gdelt.client import GdeltHttp
from app.connectors.gdelt.gkg import normalize_row, split_rows
from app.connectors.gdelt.slots import SLOT, parse_lastupdate, parse_slot, slot_range
from app.core.config import Settings

log = logging.getLogger(__name__)

FEEDS = {
    # feed: (update listing, file suffix)
    "english": ("lastupdate.txt", ".gkg.csv.zip"),
    "translation": ("lastupdate-translation.txt", ".translation.gkg.csv.zip"),
}


class GdeltGkgConnector(BaseConnector):
    """GDELT 2.0 GKG, one 15-minute file per batch.

    Without a checkpoint, starts `initial_slots` slots before the latest one. With one, continues
    from the next slot. At most `max_slots` per run; a run that is further behind catches up
    over the following runs. `start`/`end` select an explicit range (manual backfill).
    """

    provider = "gdelt"

    def __init__(self, settings: Settings, http: GdeltHttp, feed: str = "english", *, initial_slots: int = 1,
                 max_slots: int | None = None, start: str | None = None, end: str | None = None):
        if feed not in FEEDS:
            raise ValueError(f"unknown GDELT feed {feed!r}")
        self.s, self.http, self.feed = settings, http, feed
        self.initial_slots = max(1, initial_slots)
        self.max_slots = max_slots or settings.gdelt_max_slots_per_run
        self.start = parse_slot(start) if start else None
        self.end = parse_slot(end) if end else None

    def plan(self, checkpoint: str | None) -> tuple[list[str], str, str]:
        """Slots to fetch this run, plus the latest slot and its MD5 from the provider listing."""
        listing, suffix = FEEDS[self.feed]
        latest, _, md5 = parse_lastupdate(self.http.get_text(f"{self.s.gdelt_base_url}/{listing}"), suffix)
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
        return slots[: self.max_slots], latest, md5

    def fetch_updates(self, checkpoint: str | None = None) -> Iterator[Batch]:
        slots, latest, md5 = self.plan(checkpoint)
        suffix = FEEDS[self.feed][1]
        for slot in slots:
            text = self.http.get_zipped_csv(f"{self.s.gdelt_base_url}/{slot}{suffix}", md5 if slot == latest else None)
            retrieved = datetime.now(UTC)
            if text is None:
                log.warning("gdelt slot missing", extra={"feed": self.feed, "slot": slot})
                yield Batch(cursor=slot, records=[], missing=True, retrieved_at=retrieved)
                continue
            rows = split_rows(text)
            records = [a for a in map(self.normalize, rows) if a]
            yield Batch(cursor=slot, records=records, fetched=len(rows), rejected=len(rows) - len(records), retrieved_at=retrieved)

    def normalize(self, record: list[str]) -> NormalizedArticle | None:
        return normalize_row(record, self.feed)
