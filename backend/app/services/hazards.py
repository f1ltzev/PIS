"""One ingestion pass of the hazard feeds, shared by the CLI and the scheduler. A failing feed
does not stop the others; its run row records the failure."""
import logging

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.connectors.hazards.common import FeedHttp
from app.connectors.hazards.eonet import EonetEventConnector
from app.connectors.hazards.gdacs import GdacsAlertConnector
from app.connectors.hazards.usgs import UsgsEarthquakeConnector
from app.core.config import Settings
from app.repositories.hazards import persist_hazards
from app.services.ingestion import RunSummary, run_ingestion

log = logging.getLogger(__name__)
CONNECTORS = {"usgs": UsgsEarthquakeConnector, "gdacs": GdacsAlertConnector, "eonet": EonetEventConnector}


def enabled_providers(sessions: sessionmaker[Session]) -> set[str]:
    """Providers whose registry row is enabled (all of them before the registry is synced)."""
    with sessions() as s:
        rows = s.execute(text("SELECT provider, enabled FROM source_registry WHERE provider = ANY(:p)"),
                         {"p": list(CONNECTORS)}).all()
    if not rows:
        return set(CONNECTORS)
    return {p for p, on in rows if on}


def run_hazards(sessions: sessionmaker[Session], settings: Settings, providers: list[str] | None = None,
                http: FeedHttp | None = None) -> list[RunSummary]:
    providers = providers or sorted(enabled_providers(sessions))
    own = http is None
    http = http or FeedHttp(settings)
    out = []
    try:
        for name in providers:
            try:
                summary = run_ingestion(sessions, CONNECTORS[name](settings, http), persist_hazards)
                log.info("feed done", extra={"feed": name, "status": summary.status, "inserted": summary.inserted, "updated": summary.updated})
                out.append(summary)
            except Exception:  # noqa: BLE001 - the run row records the failure; continue with the others
                log.exception("feed failed", extra={"feed": name})
    finally:
        if own:
            http.close()
    return out
