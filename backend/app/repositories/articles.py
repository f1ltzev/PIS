import uuid
from collections.abc import Iterable, Sequence
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.connectors.base import NormalizedArticle
from app.models import Article, IngestionRun, Source

CHUNK = 500


def ensure_sources(session: Session, provider: str, domains: Iterable[str], source_type: str, license_policy: str) -> dict[str, uuid.UUID]:
    """domain → source id; creates missing sources. Safe under concurrent runs."""
    domains = sorted(set(d for d in domains if d))
    if not domains:
        return {}
    for i in range(0, len(domains), CHUNK):
        chunk = domains[i : i + CHUNK]
        session.execute(
            insert(Source)
            .values([{"provider": provider, "domain": d, "publisher_name": d, "source_type": source_type, "license_policy": license_policy} for d in chunk])
            .on_conflict_do_nothing(index_elements=["provider", "domain"])
        )
    rows = session.execute(select(Source.domain, Source.id).where(Source.provider == provider, Source.domain.in_(domains)))
    return {domain: sid for domain, sid in rows}


def insert_articles(session: Session, provider: str, records: Sequence[NormalizedArticle], source_ids: dict[str, uuid.UUID],
                    run_id: uuid.UUID, retrieved_at: datetime) -> tuple[int, int]:
    """Insert new articles; existing ones (same provider record ID or normalized URL) are left as they are,
    except stubs (an article known only by its URL, created for an event source), which are completed.
    Returns (inserted, completed stubs)."""
    inserted = completed = 0
    for i in range(0, len(records), CHUNK):
        chunk = records[i : i + CHUNK]
        rows = [
            {
                "provider": provider,
                "provider_record_id": a.provider_record_id,
                "source_id": source_ids.get(a.domain) if a.domain else None,
                "ingestion_run_id": run_id,
                "title": a.title,
                "url": a.url,
                "url_hash": a.url_hash,
                "language": a.language,
                "published_at": a.published_at,
                "provider_seen_at": a.provider_seen_at,
                "retrieved_at": retrieved_at,
                "content_hash": a.content_hash,
                "raw_metadata": a.raw_metadata,
            }
            for a in chunk
        ]
        result = session.execute(insert(Article).values(rows).on_conflict_do_nothing().returning(Article.url_hash))
        new = {h for (h,) in result}
        inserted += len(new)
        completed += _complete_stubs(session, provider, [(a, r) for a, r in zip(chunk, rows) if a.url_hash not in new and a.provider_record_id])
    return inserted, completed


def _complete_stubs(session: Session, provider: str, pairs: list[tuple[NormalizedArticle, dict]]) -> int:
    """Fill stubs (no provider record ID) that share a URL with records that were not inserted."""
    if not pairs:
        return 0
    by_hash = {a.url_hash: r for a, r in pairs}
    stubs = session.execute(
        select(Article.id, Article.url_hash).where(Article.provider == provider, Article.url_hash.in_(list(by_hash)), Article.provider_record_id.is_(None))
    ).all()
    taken = set(session.scalars(select(Article.provider_record_id).where(
        Article.provider == provider, Article.provider_record_id.in_([by_hash[h]["provider_record_id"] for _, h in stubs]))))
    n = 0
    for aid, h in stubs:
        r = by_hash[h]
        if r["provider_record_id"] in taken:
            continue
        session.execute(update(Article).where(Article.id == aid).values(
            provider_record_id=r["provider_record_id"], source_id=r["source_id"], title=r["title"], language=r["language"],
            provider_seen_at=r["provider_seen_at"], content_hash=r["content_hash"], raw_metadata=r["raw_metadata"],
            geo_resolved_at=None,  # now it has place mentions to resolve
        ))
        n += 1
    return n


def latest_checkpoint(session: Session, provider: str, feed: str | None) -> str | None:
    """Furthest committed cursor across all runs. Cursors are fixed-width timestamps, so max() is the newest."""
    return session.scalar(
        select(func.max(IngestionRun.cursor_or_checkpoint)).where(IngestionRun.provider == provider, IngestionRun.feed == feed)
    )
