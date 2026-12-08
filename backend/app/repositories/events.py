"""Persistence of provider event records as canonical events with their sources (plan, stages C-F).

Everything for one slot runs in the caller's transaction, so a failure leaves nothing half-written.

* Geography: the provider's action location goes through the same GeoIndex as article mentions.
  Records whose country does not match the map are skipped (counted, not guessed).
* Grouping: records with the same CAMEO root, day, provider place and actor countries are one
  event. The provider place is GDELT's feature ID for cities, its ADM1 code for regions, the
  country otherwise. Anything else stays separate: two reports of "fighting in a region on one
  day" may be different fights, but merging them would be worse than showing two.
* Sources: the record's own source URL plus every web mention. Articles are matched by
  normalized URL; an article not ingested yet is stored as a stub (URL and site only), which the
  GKG ingestion completes when it sees the same URL.
* Evidence: `corroborated` when at least two independent sources report the event. Independent
  means a different site, and copies of one headline on several sites count once. `disputed`
  and `resolved` are never assigned automatically (they need contradiction or follow-up
  evidence the provider does not supply); refresh_evidence leaves them unchanged.
"""
import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import bindparam, func, literal_column, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.connectors.base import Batch, BaseConnector
from app.connectors.gdelt.events import EventRecord, MentionRecord
from app.models import Article, Event, EventSource, IngestionRun, ProviderEvent
from app.repositories.articles import CHUNK, ensure_sources
from app.services.geo_resolver import GeoIndex
from app.services.normalize import normalize_url, sha256
from app.services.taxonomy import event_type

MAX_ACTORS = 6
STUB_MARK = "gdelt_events"


def cluster_key(r: EventRecord) -> str:
    if r.precision == "city":
        place = r.geo_feature_id or (f"{r.lat:.2f},{r.lon:.2f}" if r.lat is not None else "")
    elif r.precision == "admin1":
        place = r.geo_adm1 or ""
    else:
        place = ""
    actors = ",".join(sorted({c for c in (r.actor1_country, r.actor2_country) if c}))
    return f"gdelt|{r.cameo_root}|{r.event_date.isoformat()}|{r.precision}|{r.geo_fips}|{place}|{actors}"


def _domain(url: str, given: str | None) -> str | None:
    if given:
        return given
    host = (urlsplit(url).hostname or "").lower()
    return host.removeprefix("www.") or None


@dataclass
class _Group:
    records: list[EventRecord]
    country_id: str
    region_id: str | None
    city_id: str | None
    point: tuple[float, float] | None


class EventPersister:
    """Persists one events batch; used by app.services.ingestion.run_ingestion."""

    def __init__(self, index: GeoIndex):
        self.index = index

    def _groups(self, events: Iterable[EventRecord]) -> tuple[dict[str, _Group], int]:
        groups: dict[str, _Group] = {}
        unmatched = 0
        for r in events:
            res = self.index.resolve({"precision": r.precision, "fips": r.geo_fips, "adm1": r.geo_adm1, "name": r.geo_name, "lat": r.lat, "lon": r.lon})
            if not res.country_id:
                unmatched += 1
                continue
            key = cluster_key(r)
            g = groups.get(key)
            if g is None:
                groups[key] = _Group([r], res.country_id, res.region_id, res.city_id, res.point if r.precision == "city" else None)
            else:
                g.records.append(r)
        return groups, unmatched

    def __call__(self, session: Session, connector: BaseConnector, run: IngestionRun, batch: Batch) -> dict:
        events = [r for r in batch.records if isinstance(r, EventRecord)]
        mentions = [r for r in batch.records if isinstance(r, MentionRecord)]
        groups, unmatched = self._groups(events)

        # 1. Canonical events (upsert by grouping key).
        key_to_event: dict[str, uuid.UUID] = {}
        created = 0
        rows = []
        for key, g in groups.items():
            first = g.records[0]
            t = event_type(first.cameo_root)
            actors: list[str] = []
            for r in g.records:
                for name in (r.actor1_name, r.actor2_name):
                    if name and name not in actors and len(actors) < MAX_ACTORS:
                        actors.append(name)
            rows.append({
                "cluster_key": key, "title": f"{t.label} in {first.geo_name}" if first.geo_name else t.label,
                "category": t.category, "event_type": t.event_type, "cameo_root": t.cameo_root, "event_date": first.event_date,
                "country_id": g.country_id, "region_id": g.region_id, "city_id": g.city_id,
                "location_name": first.geo_name, "location_precision": first.precision,
                "geom": f"SRID=4326;POINT({g.point[0]} {g.point[1]})" if g.point else None, "actors": actors,
                "first_seen_at": min(r.seen_at for r in g.records), "last_seen_at": max(r.seen_at for r in g.records),
            })
        for i in range(0, len(rows), CHUNK):
            stmt = insert(Event).values(rows[i : i + CHUNK])
            stmt = stmt.on_conflict_do_update(
                index_elements=[Event.cluster_key],
                set_={"first_seen_at": func.least(Event.first_seen_at, stmt.excluded.first_seen_at),
                      "last_seen_at": func.greatest(Event.last_seen_at, stmt.excluded.last_seen_at),
                      "updated_at": func.now()},
            ).returning(Event.id, Event.cluster_key, literal_column("xmax = 0"))
            for eid, key, is_new in session.execute(stmt):
                key_to_event[key] = eid
                created += bool(is_new)

        # 2. Provider records (provenance), each pointing at its event.
        pid_to_event: dict[str, uuid.UUID] = {}
        prow = []
        for key, g in groups.items():
            for r in g.records:
                pid_to_event[r.provider_event_id] = key_to_event[key]
                prow.append({
                    "provider": connector.provider, "provider_event_id": r.provider_event_id, "event_id": key_to_event[key],
                    "ingestion_run_id": run.id, "seen_at": r.seen_at, "event_date": r.event_date, "event_code": r.event_code,
                    "is_root": r.is_root, "quad_class": r.quad_class, "goldstein": r.goldstein, "num_mentions": r.num_mentions,
                    "num_sources": r.num_sources, "num_articles": r.num_articles, "avg_tone": r.avg_tone,
                    "actor1_name": r.actor1_name, "actor1_country": r.actor1_country, "actor2_name": r.actor2_name,
                    "actor2_country": r.actor2_country, "geo_type": r.geo_type, "geo_name": r.geo_name, "geo_fips": r.geo_fips,
                    "geo_adm1": r.geo_adm1, "geo_feature_id": r.geo_feature_id, "lat": r.lat, "lon": r.lon, "source_url": r.source_url,
                })
        inserted = 0
        for i in range(0, len(prow), CHUNK):
            res = session.execute(insert(ProviderEvent).values(prow[i : i + CHUNK]).on_conflict_do_nothing().returning(ProviderEvent.provider_event_id))
            inserted += len(res.all())

        # Mentions of events stored in earlier slots.
        older = sorted({m.provider_event_id for m in mentions} - pid_to_event.keys())
        for i in range(0, len(older), CHUNK):
            q = select(ProviderEvent.provider_event_id, ProviderEvent.event_id).where(
                ProviderEvent.provider == connector.provider, ProviderEvent.provider_event_id.in_(older[i : i + CHUNK]))
            for pid, eid in session.execute(q):
                pid_to_event[pid] = eid

        # 3. Sources.
        links = []  # (event_id, url, domain, seen_at, role, confidence); first reports first, so they win on conflict
        for key, g in groups.items():
            for r in g.records:
                if r.source_url:
                    links.append((key_to_event[key], r.source_url, None, r.seen_at, "first_report", None))
        for m in mentions:
            eid = pid_to_event.get(m.provider_event_id)
            if eid:
                links.append((eid, m.url, m.source_name, m.seen_at, "mention", m.confidence))
        article_ids, stubs = self._articles(session, connector, run, links, batch.retrieved_at or datetime.now(UTC))
        srows, seen_pairs = [], set()
        for eid, url, _, seen, role, conf in links:
            norm = normalize_url(url)
            aid = article_ids.get(sha256(norm)) if norm else None
            if aid and (eid, aid) not in seen_pairs:
                seen_pairs.add((eid, aid))
                srows.append({"event_id": eid, "article_id": aid, "source_role": role, "first_seen_at": seen, "provider_confidence": conf})
        linked = 0
        for i in range(0, len(srows), CHUNK):
            res = session.execute(insert(EventSource).values(srows[i : i + CHUNK]).on_conflict_do_nothing().returning(EventSource.event_id))
            linked += len(res.all())

        touched = sorted({s["event_id"] for s in srows} | set(key_to_event.values()))
        refresh_evidence(session, event_ids=touched)
        return {"inserted": inserted, "duplicates": sum(len(g.records) for g in groups.values()) - inserted, "updated": 0,
                "events_created": created, "events_touched": len(touched), "unmatched_location": unmatched,
                "sources_linked": linked, "article_stubs": stubs}

    def _articles(self, session: Session, connector: BaseConnector, run: IngestionRun, links: list, retrieved_at: datetime) -> tuple[dict[str, uuid.UUID], int]:
        """url_hash → article id for every linked URL; creates stubs for URLs not ingested yet."""
        wanted: dict[str, tuple[str, str | None, datetime]] = {}
        for _, url, domain, seen, _, _ in links:
            norm = normalize_url(url)
            if norm:
                h = sha256(norm)
                if h not in wanted or seen < wanted[h][2]:
                    wanted[h] = (url, _domain(norm, domain), seen)
        ids: dict[str, uuid.UUID] = {}
        hashes = sorted(wanted)
        for i in range(0, len(hashes), CHUNK):
            q = select(Article.url_hash, Article.id).where(Article.provider == connector.provider, Article.url_hash.in_(hashes[i : i + CHUNK]))
            for h, aid in session.execute(q):
                ids[h] = aid
        missing = [h for h in hashes if h not in ids]
        if not missing:
            return ids, 0
        sources = ensure_sources(session, connector.provider, (wanted[h][1] for h in missing), connector.source_type, connector.license_policy)
        now = datetime.now(UTC)
        stubs = 0
        for i in range(0, len(missing), CHUNK):
            rows = [{
                "provider": connector.provider, "provider_record_id": None, "source_id": sources.get(wanted[h][1]),
                "ingestion_run_id": run.id, "title": None, "url": wanted[h][0], "url_hash": h, "language": None,
                "published_at": None, "provider_seen_at": wanted[h][2], "retrieved_at": retrieved_at, "content_hash": None,
                "raw_metadata": {"stub": STUB_MARK}, "geo_resolved_at": now,  # no place mentions to resolve until GKG completes it
            } for h in missing[i : i + CHUNK]]
            res = session.execute(insert(Article).values(rows).on_conflict_do_nothing().returning(Article.url_hash, Article.id))
            for h, aid in res:
                ids[h] = aid
                stubs += 1
        # A concurrent run may have inserted some of them first.
        rest = [h for h in missing if h not in ids]
        if rest:
            for h, aid in session.execute(select(Article.url_hash, Article.id).where(Article.provider == connector.provider, Article.url_hash.in_(rest))):
                ids[h] = aid
        return ids, stubs


_EVIDENCE_SQL = """
UPDATE events e SET
  n_articles = c.n_articles,
  n_domains = c.n_domains,
  n_independent = LEAST(c.n_domains, c.n_groups),
  status = CASE WHEN e.status NOT IN ('unverified', 'reported', 'corroborated') THEN e.status
                WHEN LEAST(c.n_domains, c.n_groups) >= 2 THEN 'corroborated' ELSE 'reported' END,
  updated_at = now()
FROM (
  SELECT es.event_id,
         count(*) AS n_articles,
         count(DISTINCT coalesce(s.domain, a.url_hash)) AS n_domains,
         count(DISTINCT coalesce(a.content_hash, 'd:' || coalesce(s.domain, a.url_hash))) AS n_groups
  FROM event_sources es
  JOIN articles a ON a.id = es.article_id
  LEFT JOIN sources s ON s.id = a.source_id
  WHERE {where}
  GROUP BY es.event_id
) c
WHERE e.id = c.event_id
  AND (e.n_articles, e.n_domains, e.n_independent) IS DISTINCT FROM (c.n_articles, c.n_domains, LEAST(c.n_domains, c.n_groups))
"""


def refresh_evidence(session: Session, *, event_ids: list[uuid.UUID] | None = None, since: datetime | None = None) -> int:
    """Recompute source counts and status. Call for touched events after each batch, and for recent
    events after GKG ingestion (a stub that gains its headline can reveal two sites as copies)."""
    if event_ids is not None:
        if not event_ids:
            return 0
        total = 0
        for i in range(0, len(event_ids), CHUNK):
            stmt = text(_EVIDENCE_SQL.format(where="es.event_id IN :ids")).bindparams(bindparam("ids", expanding=True))
            total += session.execute(stmt, {"ids": event_ids[i : i + CHUNK]}).rowcount
        return total
    since = since or datetime.now(UTC) - timedelta(hours=48)
    stmt = text(_EVIDENCE_SQL.format(where="es.event_id IN (SELECT id FROM events WHERE last_seen_at >= :since)"))
    return session.execute(stmt, {"since": since}).rowcount
