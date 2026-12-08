"""Source manifest and freshness (plan v1.1, sections 19.9 and 24).

The manifest is the single place that describes each connector feed: its class, terms,
coverage and how often it should update. `sync_registry` writes it to `source_registry`
(keeping an operator's `enabled` choice); `source_health` adds run health and freshness,
computed from `ingestion_runs`.
"""
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.source_registry import SourceRegistry


@dataclass(frozen=True)
class SourceSpec:
    source_id: str
    provider: str
    feed: str
    display_name: str
    provider_type: str
    source_class: str
    base_url: str
    access_method: str
    authentication_type: str
    polling_interval_s: int
    delayed_after_s: int
    stale_after_s: int
    supported_categories: list[str] = field(default_factory=list)
    coverage_geographies: list[str] = field(default_factory=lambda: ["global"])
    documentation_url: str | None = None
    terms_url: str | None = None
    license_name: str | None = None
    attribution_text: str | None = None
    retention_policy: str | None = None
    known_reporting_gaps: str | None = None
    notes: str | None = None
    enabled: bool = True


_GDELT = dict(provider="gdelt", provider_type="news_aggregator", source_class="news_reporting",
              base_url="http://data.gdeltproject.org/gdeltv2/", access_method="bulk_download", authentication_type="none",
              polling_interval_s=900, delayed_after_s=1800, stale_after_s=3600,
              documentation_url="https://www.gdeltproject.org/data.html", terms_url="https://www.gdeltproject.org/about.html#termsofuse",
              license_name="GDELT terms of use (open, attribution)", attribution_text="Data: The GDELT Project",
              retention_policy="metadata only (titles, URLs, codes); article text is not stored")

MANIFEST: tuple[SourceSpec, ...] = (
    SourceSpec("gdelt-gkg-english", feed="english", display_name="GDELT 2.0 GKG (English)",
               supported_categories=["news_mentions"],
               known_reporting_gaps="English-language web news only; coverage follows media attention.", **_GDELT),
    SourceSpec("gdelt-gkg-translation", feed="translation", display_name="GDELT 2.0 GKG (translated)",
               supported_categories=["news_mentions"],
               known_reporting_gaps="Machine-translated subset of non-English news.", **_GDELT),
    SourceSpec("gdelt-events", feed="events", display_name="GDELT 2.0 Events (automatic coding)",
               supported_categories=["conflict", "protest", "coercion", "tension", "aid"],
               known_reporting_gaps="Automatic CAMEO coding of news: type, place and actors can be wrong.", **_GDELT),
    SourceSpec("usgs-earthquakes", provider="usgs", feed="earthquakes", display_name="USGS real-time earthquakes",
               provider_type="scientific_agency", source_class="official_measurement",
               base_url="https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/", access_method="api",
               authentication_type="none", polling_interval_s=900, delayed_after_s=1800, stale_after_s=3600,
               supported_categories=["earthquake", "tsunami"],
               documentation_url="https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php",
               terms_url="https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits",
               license_name="US public domain", attribution_text="Earthquake data: U.S. Geological Survey",
               known_reporting_gaps="Global feed lists M2.5+ worldwide; smaller events mostly in the United States. "
                                    "Early magnitudes and locations are revised."),
    SourceSpec("gdacs-alerts", provider="gdacs", feed="alerts", display_name="GDACS disaster alerts",
               provider_type="intergovernmental_service", source_class="official_alert",
               base_url="https://www.gdacs.org/gdacsapi/api/", access_method="api", authentication_type="none",
               polling_interval_s=900, delayed_after_s=3600, stale_after_s=4 * 3600,
               supported_categories=["earthquake", "tropical_cyclone", "flood", "volcanic_activity", "drought", "wildfire"],
               documentation_url="https://www.gdacs.org/gdacsapi/swagger/index.html",
               terms_url="https://www.gdacs.org/About/termofuse.aspx",
               license_name="GDACS terms of use (attribution required)",
               attribution_text="Alerts: GDACS, Global Disaster Alert and Coordination System (UN, European Commission)",
               known_reporting_gaps="Alert levels are model estimates of humanitarian impact, not damage reports."),
    SourceSpec("eonet-events", provider="eonet", feed="events", display_name="NASA EONET natural events",
               provider_type="scientific_agency", source_class="official_record",
               base_url="https://eonet.gsfc.nasa.gov/api/v3/", access_method="api", authentication_type="none",
               polling_interval_s=3600, delayed_after_s=3 * 3600, stale_after_s=12 * 3600,
               supported_categories=["wildfire", "severe_storm", "volcanic_activity", "flood", "drought", "dust_storm",
                                     "landslide", "extreme_heat", "other_hazard"],
               documentation_url="https://eonet.gsfc.nasa.gov/docs/v3", terms_url="https://www.nasa.gov/nasa-brand-center/images-and-media/",
               license_name="NASA open data", attribution_text="Natural events: NASA EONET",
               known_reporting_gaps="Curated catalogue that links to other agencies; not an emergency alert feed, "
                                    "and events can be added hours or days after they start.",
               notes="Class official_record: a curated agency catalogue of events, not a measurement or an alert."),
    SourceSpec("nasa-firms", provider="firms", feed="hotspots", display_name="NASA FIRMS active fires",
               provider_type="scientific_agency", source_class="official_measurement",
               base_url="https://firms.modaps.eosdis.nasa.gov/api/", access_method="api", authentication_type="api_key",
               polling_interval_s=3 * 3600, delayed_after_s=6 * 3600, stale_after_s=24 * 3600,
               supported_categories=["wildfire"], documentation_url="https://firms.modaps.eosdis.nasa.gov/api/",
               attribution_text="Fire data: NASA FIRMS", enabled=False,
               known_reporting_gaps="A hotspot is a satellite thermal detection, not a confirmed wildfire.",
               notes="Not connected: needs a free MAP_KEY that the operator must request and configure."),
    SourceSpec("reliefweb-reports", provider="reliefweb", feed="reports", display_name="ReliefWeb humanitarian reports",
               provider_type="intergovernmental_service", source_class="intergovernmental_dataset",
               base_url="https://api.reliefweb.int/v2/", access_method="api", authentication_type="app_name",
               polling_interval_s=3600, delayed_after_s=6 * 3600, stale_after_s=24 * 3600,
               supported_categories=["humanitarian"], documentation_url="https://apidoc.reliefweb.int/",
               attribution_text="Reports: ReliefWeb (UN OCHA)", enabled=False,
               notes="Not connected: the API needs an approved appname that the operator must register."),
)
BY_ID = {s.source_id: s for s in MANIFEST}
BY_FEED = {(s.provider, s.feed): s for s in MANIFEST}


def sync_registry(session: Session) -> int:
    """Upsert the manifest. An operator's `enabled` change survives; new rows take the default."""
    rows = [asdict(s) for s in MANIFEST]
    stmt = insert(SourceRegistry).values(rows)
    keep = {"source_id", "enabled"}
    stmt = stmt.on_conflict_do_update(
        index_elements=[SourceRegistry.source_id],
        set_={**{c: stmt.excluded[c] for c in rows[0] if c not in keep}, "updated_at": text("now()")},
    )
    return session.execute(stmt).rowcount


def freshness(now: datetime, last_success: datetime | None, last_failure: datetime | None,
              delayed_after_s: int, stale_after_s: int) -> str:
    """fresh | delayed | stale | unavailable | unknown, from the source's own thresholds."""
    if last_success is None:
        return "unavailable" if last_failure else "unknown"
    age = (now - last_success).total_seconds()
    if age <= delayed_after_s:
        return "fresh"
    if last_failure and last_failure > last_success and age > stale_after_s:
        return "unavailable"
    return "delayed" if age <= stale_after_s else "stale"


_HEALTH_SQL = text("""
SELECT r.*,
       h.last_success_at, h.last_failure_at, h.last_run_status, h.last_error
FROM source_registry r
LEFT JOIN LATERAL (
  SELECT max(finished_at) FILTER (WHERE status IN ('succeeded', 'partial')) AS last_success_at,
         max(finished_at) FILTER (WHERE status IN ('failed', 'abandoned'))  AS last_failure_at,
         (array_agg(status ORDER BY started_at DESC))[1]                     AS last_run_status,
         (array_agg(error_message ORDER BY started_at DESC))[1]              AS last_error
  FROM ingestion_runs i
  WHERE i.provider = r.provider AND i.feed = r.feed AND i.started_at > now() - interval '30 days'
) h ON true
ORDER BY r.enabled DESC, r.source_id
""")


def source_health(session: Session, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(UTC)
    out = []
    for row in session.execute(_HEALTH_SQL).mappings():
        d = dict(row)
        d["freshness"] = (freshness(now, d["last_success_at"], d["last_failure_at"], d["delayed_after_s"], d["stale_after_s"])
                          if d["enabled"] else "unknown")
        # Error messages are internal; expose only whether the last run failed.
        d["last_run_failed"] = d.pop("last_run_status") in ("failed", "abandoned")
        d.pop("last_error")
        out.append(d)
    return out
