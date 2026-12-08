"""Manual one-shot ingestion.

    uv run python -m workers.ingestion gdelt                      # continue from the checkpoint (first run: latest slot)
    uv run python -m workers.ingestion gdelt --initial-slots 4    # first run: last hour
    uv run python -m workers.ingestion gdelt --feed translation
    uv run python -m workers.ingestion gdelt --feed events        # GDELT Events + Mentions -> canonical events
    uv run python -m workers.ingestion gdelt --feed all           # both article feeds, then events
    uv run python -m workers.ingestion gdelt --from 20261208060000 --to 20261208064500
    uv run python -m workers.ingestion hazards                    # USGS, GDACS and EONET (enabled ones)
    uv run python -m workers.ingestion hazards --source usgs

Exit code: 0 succeeded, 1 failed, 2 partial (some batches committed before the failure).
"""
import argparse
import json
import sys
from dataclasses import asdict

from app.connectors.gdelt.client import GdeltHttp
from app.connectors.gdelt.connector import FEEDS, GdeltGkgConnector
from app.connectors.gdelt.events import GdeltEventsConnector
from app.core.config import get_settings
from app.core.database import get_sessionmaker
from app.core.logging import configure_logging
from app.repositories.events import EventPersister, refresh_evidence
from app.services.geo_processing import resolve_pending
from app.services.geo_resolver import GeoIndex
from app.services.hazards import CONNECTORS, run_hazards
from app.services.ingestion import run_ingestion

EXIT = {"succeeded": 0, "failed": 1, "partial": 2}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m workers.ingestion", description="Run one ingestion pass.")
    sub = p.add_subparsers(dest="provider", required=True)
    g = sub.add_parser("gdelt", help="GDELT 2.0 GKG and Events (15-minute updates)")
    g.add_argument("--feed", choices=[*FEEDS, "events", "all"], default="english")
    g.add_argument("--initial-slots", type=int, default=1, help="slots to fetch when there is no checkpoint yet")
    g.add_argument("--max-slots", type=int, help="cap per run (default: GDELT_MAX_SLOTS_PER_RUN)")
    g.add_argument("--from", dest="start", help="explicit range start, YYYYMMDDHHMMSS (UTC, 15-minute slot)")
    g.add_argument("--to", dest="end", help="explicit range end, inclusive")
    g.add_argument("--no-resolve", action="store_true", help="skip matching place mentions to the map's geography")
    h = sub.add_parser("hazards", help="USGS earthquakes, GDACS alerts, NASA EONET events")
    h.add_argument("--source", choices=[*CONNECTORS, "all"], default="all")
    args = p.parse_args(argv)

    settings = get_settings()
    configure_logging(settings.log_level)
    if args.provider == "hazards":
        if not settings.hazards_enabled:
            print("hazard feeds are disabled (HAZARDS_ENABLED=false)", file=sys.stderr)
            return 1
        summaries = run_hazards(get_sessionmaker(), settings, None if args.source == "all" else [args.source])
        for summary in summaries:
            out = asdict(summary)
            out["batches"] = len(summary.batches)
            print(json.dumps(out, ensure_ascii=False, default=str))
        return max((EXIT[x.status] for x in summaries), default=1)
    if not settings.gdelt_enabled:
        print("GDELT is disabled (GDELT_ENABLED=false)", file=sys.stderr)
        return 1

    http = GdeltHttp(settings)
    sessions = get_sessionmaker()
    feeds = [*FEEDS, "events"] if args.feed == "all" else [args.feed]
    worst = 0
    try:
        for feed in feeds:
            kw = {"initial_slots": args.initial_slots, "max_slots": args.max_slots, "start": args.start, "end": args.end}
            if feed == "events":
                if not args.no_resolve:  # articles first, so event sources find their headlines
                    print(json.dumps({"geo_resolution": vars(resolve_pending(sessions))}))
                with sessions() as s:
                    persister = EventPersister(GeoIndex.load(s))
                summary = run_ingestion(sessions, GdeltEventsConnector(settings, http, **kw), persister)
            else:
                summary = run_ingestion(sessions, GdeltGkgConnector(settings, http, feed, **kw))
            out = asdict(summary)
            out["batches"] = len(summary.batches)
            print(json.dumps(out, ensure_ascii=False, default=str))
            worst = max(worst, EXIT[summary.status])
    finally:
        http.close()
    if not args.no_resolve:
        print(json.dumps({"geo_resolution": vars(resolve_pending(sessions))}))
    with sessions() as s, s.begin():
        print(json.dumps({"evidence_refreshed": refresh_evidence(s)}))
    return worst


if __name__ == "__main__":
    sys.exit(main())
