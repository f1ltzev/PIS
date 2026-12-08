"""Runs a connector and persists its output with the same guarantees for every provider:

* each batch (articles + cursor + run counters) is committed in one transaction, so a crash
  or provider failure never loses committed data and never moves the checkpoint past it;
* a provider failure ends the run as `failed` (nothing committed) or `partial`, with the error
  recorded, and existing data is untouched;
* rerunning is idempotent: duplicates are rejected by unique constraints in the database.

What a batch contains and how it is written is the persister's job (articles by default,
events with app.repositories.events.EventPersister); the run lifecycle is shared.
"""
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from app.connectors.base import Batch, BaseConnector
from app.models import IngestionRun
from app.repositories.articles import ensure_sources, insert_articles, latest_checkpoint

log = logging.getLogger(__name__)
STALE_AFTER = timedelta(hours=1)
MAX_DETAIL_BATCHES = 200


@dataclass
class RunSummary:
    run_id: str
    provider: str
    feed: str | None
    status: str
    checkpoint_before: str | None
    checkpoint_after: str | None
    fetched: int = 0
    inserted: int = 0
    updated: int = 0
    duplicates: int = 0
    rejected: int = 0
    batches: list[dict] = field(default_factory=list)
    error: str | None = None


def _abandon_stale(session: Session, provider: str, feed: str | None) -> None:
    session.execute(
        update(IngestionRun)
        .where(IngestionRun.provider == provider, IngestionRun.feed == feed, IngestionRun.status == "running",
               IngestionRun.started_at < datetime.now(UTC) - STALE_AFTER)
        .values(status="abandoned", finished_at=datetime.now(UTC), error_message="process ended without finishing the run")
    )


Persister = Callable[[Session, BaseConnector, IngestionRun, Batch], dict]


def persist_articles(session: Session, connector: BaseConnector, run: IngestionRun, batch: Batch) -> dict:
    """Default persister: article records (GKG)."""
    sources = ensure_sources(session, connector.provider, (a.domain for a in batch.records), connector.source_type, connector.license_policy)
    inserted, updated = insert_articles(session, connector.provider, batch.records, sources, run.id, batch.retrieved_at or datetime.now(UTC))
    return {"inserted": inserted, "duplicates": len(batch.records) - inserted - updated, "updated": updated}


def _persist(session: Session, connector: BaseConnector, run: IngestionRun, batch: Batch, summary: RunSummary, persist: Persister) -> dict:
    result = persist(session, connector, run, batch)
    info = {"cursor": batch.cursor, "missing": batch.missing, "fetched": batch.fetched, "rejected": batch.rejected, **result}
    run.records_fetched += batch.fetched
    run.records_inserted += result["inserted"]
    run.records_updated += result.get("updated", 0)
    run.records_skipped += result["duplicates"] + batch.rejected
    run.cursor_or_checkpoint = batch.cursor
    if len(summary.batches) < MAX_DETAIL_BATCHES:
        run.details = {**run.details, "batches": [*summary.batches, info]}
    return info


def run_ingestion(sessions: sessionmaker[Session], connector: BaseConnector, persist: Persister = persist_articles) -> RunSummary:
    with sessions() as s:
        _abandon_stale(s, connector.provider, connector.feed)
        checkpoint = latest_checkpoint(s, connector.provider, connector.feed)
        run = IngestionRun(provider=connector.provider, feed=connector.feed, status="running", details={})
        s.add(run)
        s.commit()
        run_id = run.id
    summary = RunSummary(run_id=str(run_id), provider=connector.provider, feed=connector.feed, status="running",
                         checkpoint_before=checkpoint, checkpoint_after=checkpoint)
    log.info("ingestion started", extra={"run_id": summary.run_id, "provider": connector.provider, "feed": connector.feed, "checkpoint": checkpoint})

    try:
        for batch in connector.fetch_updates(checkpoint):
            with sessions() as s, s.begin():
                run = s.get(IngestionRun, run_id, with_for_update=True)
                info = _persist(s, connector, run, batch, summary, persist)
            summary.batches.append(info)
            summary.fetched += info["fetched"]
            summary.inserted += info["inserted"]
            summary.updated += info.get("updated", 0)
            summary.duplicates += info["duplicates"]
            summary.rejected += info["rejected"]
            # A backfill of an older range does not move the checkpoint back.
            summary.checkpoint_after = max(filter(None, (summary.checkpoint_after, batch.cursor)))
            log.info("batch committed", extra={"run_id": summary.run_id, **info})
        summary.status = "succeeded"
    except Exception as exc:  # noqa: BLE001 - any failure is recorded on the run, then re-raised for the caller
        summary.status = "partial" if summary.batches else "failed"
        summary.error = f"{type(exc).__name__}: {exc}"[:2000]
        log.error("ingestion failed", extra={"run_id": summary.run_id, "error": summary.error})
    finally:
        with sessions() as s, s.begin():
            run = s.get(IngestionRun, run_id)
            run.status = summary.status if summary.status != "running" else "failed"
            run.finished_at = datetime.now(UTC)
            run.error_message = summary.error
    return summary
