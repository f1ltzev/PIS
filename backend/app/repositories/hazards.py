"""Write side of hazards: upsert provider records, updating a row only when the provider changed it."""
from datetime import UTC, datetime

from sqlalchemy import func, literal_column, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.connectors.base import Batch, BaseConnector
from app.connectors.hazards.common import HazardRecord
from app.models import IngestionRun
from app.models.hazard import Hazard

CHUNK = 500
# Columns that, when different, mean the provider revised the record.
TRACKED = ("hazard_type", "provider_event_type", "evidence_status", "title", "url", "started_at", "ended_at",
           "source_updated_at", "geom", "bbox", "location_precision", "location_name", "country_id", "alert_level",
           "magnitude", "magnitude_unit", "measurements", "sources", "n_sources")


def _row(r: HazardRecord, seen: datetime) -> dict:
    return {
        "provider": r.provider, "provider_event_id": r.provider_event_id, "hazard_type": r.hazard_type,
        "provider_event_type": r.provider_event_type[:64], "source_class": r.source_class,
        "evidence_status": r.evidence_status, "title": r.title, "url": r.url, "started_at": r.started_at,
        "ended_at": r.ended_at, "source_updated_at": r.source_updated_at, "last_activity_at": r.last_activity_at,
        "geom": func.ST_SetSRID(func.ST_MakePoint(r.lon, r.lat), 4326) if r.lon is not None else None,
        "bbox": r.bbox, "location_precision": r.location_precision, "location_name": r.location_name,
        "country_id": r.country_id, "alert_level": r.alert_level, "magnitude": r.magnitude,
        "magnitude_unit": r.magnitude_unit, "measurements": r.measurements, "sources": r.sources,
        "n_sources": max(1, len({s.get("id") for s in r.sources})), "raw": r.raw,
        "first_seen_at": seen, "last_seen_at": seen,
    }


def persist_hazards(session: Session, connector: BaseConnector, run: IngestionRun, batch: Batch) -> dict:
    seen = batch.retrieved_at or datetime.now(UTC)
    countries = None
    if any(r.country_id for r in batch.records):
        countries = set(session.scalars(text("SELECT id FROM geo_countries")).all())
    inserted = updated = 0
    for i in range(0, len(batch.records), CHUNK):
        rows = []
        for r in batch.records[i:i + CHUNK]:
            if countries is not None and r.country_id not in countries:
                r.country_id = None
            rows.append(_row(r, seen))
        if not rows:
            continue
        stmt = insert(Hazard).values(rows)
        ex = stmt.excluded
        changed = func.row(*[getattr(Hazard, c) for c in TRACKED]).is_distinct_from(func.row(*[ex[c] for c in TRACKED]))
        stmt = stmt.on_conflict_do_update(
            constraint="uq_hazards_provider_event",
            set_={**{c: ex[c] for c in TRACKED}, "last_activity_at": ex.last_activity_at, "raw": ex.raw,
                  "last_seen_at": ex.last_seen_at, "updated_at": func.now()},
            where=changed,
        ).returning(literal_column("xmax = 0").label("inserted"))
        flags = session.execute(stmt).scalars().all()
        inserted += sum(1 for f in flags if f)
        updated += sum(1 for f in flags if not f)
    # Unchanged rows were not touched by the upsert; still record that the provider listed them.
    ids = [r.provider_event_id for r in batch.records]
    if ids:
        session.execute(text("UPDATE hazards SET last_seen_at = :seen WHERE provider = :p AND provider_event_id = ANY(:ids) "
                             "AND last_seen_at < :seen"), {"seen": seen, "p": connector.provider, "ids": ids})
    return {"inserted": inserted, "updated": updated, "duplicates": len(batch.records) - inserted - updated}
