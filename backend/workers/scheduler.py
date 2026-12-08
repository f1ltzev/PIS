"""Periodic ingestion for local development: every GDELT update (15 minutes), fetch both article
feeds, match place mentions to the map's geography, ingest events and refresh their evidence,
then poll the hazard feeds (USGS, GDACS, EONET).

    uv run python -m workers.scheduler

One process. A provider failure is logged and retried at the next tick; committed data and
checkpoints are never lost (see app.services.ingestion). Stop with Ctrl+C.
"""
import logging
import signal
import sys
import threading
from datetime import UTC, datetime, timedelta

from app.connectors.gdelt.client import GdeltHttp
from app.connectors.gdelt.connector import FEEDS, GdeltGkgConnector
from app.connectors.gdelt.events import GdeltEventsConnector
from app.core.config import get_settings
from app.core.database import get_sessionmaker
from app.core.logging import configure_logging
from app.repositories.events import EventPersister, refresh_evidence
from app.services.geo_processing import resolve_pending
from app.services.geo_resolver import GeoIndex
from app.services.hazards import run_hazards
from app.services.ingestion import run_ingestion
from app.sources.registry import sync_registry

log = logging.getLogger("pis.scheduler")
# GDELT publishes a slot a few minutes after its timestamp; poll a little after that.
OFFSET = timedelta(minutes=3)
PERIOD = timedelta(minutes=15)


def next_tick(now: datetime) -> datetime:
    base = now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0) + OFFSET
    while base <= now:
        base += PERIOD
    return base


def tick() -> None:
    settings = get_settings()
    http = GdeltHttp(settings)
    sessions = get_sessionmaker()
    try:
        for feed in FEEDS:
            try:
                summary = run_ingestion(sessions, GdeltGkgConnector(settings, http, feed, initial_slots=4))
                log.info("feed done", extra={"feed": feed, "status": summary.status, "inserted": summary.inserted, "checkpoint": summary.checkpoint_after})
            except Exception:  # noqa: BLE001 - keep the scheduler alive; the run row records the failure
                log.exception("feed failed", extra={"feed": feed})
        resolve_pending(sessions)
        # Events after articles: most event source URLs are then already ingested with their headline.
        try:
            with sessions() as s:
                persister = EventPersister(GeoIndex.load(s))
            summary = run_ingestion(sessions, GdeltEventsConnector(settings, http, initial_slots=4), persister)
            log.info("feed done", extra={"feed": "events", "status": summary.status, "inserted": summary.inserted, "checkpoint": summary.checkpoint_after})
            with sessions() as s, s.begin():
                log.info("evidence refreshed", extra={"events": refresh_evidence(s)})
        except Exception:  # noqa: BLE001
            log.exception("feed failed", extra={"feed": "events"})
        if settings.hazards_enabled:
            run_hazards(sessions, settings)
    finally:
        http.close()


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    if not settings.gdelt_enabled:
        log.error("GDELT is disabled (GDELT_ENABLED=false)")
        return 1
    with get_sessionmaker()() as s, s.begin():
        log.info("source registry synced", extra={"sources": sync_registry(s)})
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    while not stop.is_set():
        tick()
        when = next_tick(datetime.now(UTC))
        log.info("next run", extra={"at": when.isoformat(timespec="seconds")})
        stop.wait((when - datetime.now(UTC)).total_seconds())
    return 0


if __name__ == "__main__":
    sys.exit(main())
