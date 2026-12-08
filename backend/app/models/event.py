import uuid
from datetime import date, datetime

from geoalchemy2 import Geometry
from sqlalchemy import (Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Index, Integer, SmallInteger, String,
                        Text, func, text)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt
from app.services.taxonomy import CATEGORIES, EVIDENCE_STATES, PRECISIONS, SOURCE_CLASSES


class Event(CreatedAt, Base):
    """A canonical event: provider event records that describe the same thing, with its sources.

    Records are grouped conservatively (same event type, day, provider place and actor countries);
    ambiguous records stay separate events. `status` is assigned from the sources, never from
    the provider's own counts: `corroborated` needs at least two independent sources (different
    sites, and not copies of one headline). `geom` exists only for city-level locations; an
    event known only by its country or region has no point.
    """

    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint(f"status IN {EVIDENCE_STATES}", name="status"),
        CheckConstraint(f"category IN {CATEGORIES}", name="category"),
        CheckConstraint(f"source_class IN {SOURCE_CLASSES}", name="source_class"),
        CheckConstraint(f"location_precision IN {PRECISIONS}", name="location_precision"),
        CheckConstraint("location_precision = 'city' OR geom IS NULL", name="geom_needs_city"),
        Index("ix_events_country_last_seen", "country_id", "last_seen_at"),
        Index("ix_events_region_last_seen", "region_id", "last_seen_at"),
        Index("ix_events_last_seen", "last_seen_at"),
        Index("ix_events_category_last_seen", "category", "last_seen_at"),
        Index("ix_events_status", "status"),
        Index("ix_events_geom", "geom", postgresql_using="gist"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    # Deterministic grouping key; reprocessing the same records always finds the same event.
    cluster_key: Mapped[str] = mapped_column(Text, unique=True)
    title: Mapped[str] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(16))
    event_type: Mapped[str] = mapped_column(String(32))
    cameo_root: Mapped[str] = mapped_column(String(2))
    # Evidence status (plan v1.1 `evidence_status`); see taxonomy.EVIDENCE_STATES.
    status: Mapped[str] = mapped_column(String(24), server_default=text("'reported'"))
    # Class of the records behind the event (taxonomy.SOURCE_CLASSES): a separate dimension.
    source_class: Mapped[str] = mapped_column(String(32), server_default=text("'news_reporting'"))
    # The provider gives a day, not a time.
    event_date: Mapped[date] = mapped_column(Date)
    country_id: Mapped[str] = mapped_column(ForeignKey("geo_countries.id"))
    region_id: Mapped[str | None] = mapped_column(ForeignKey("geo_regions.id"))
    city_id: Mapped[str | None] = mapped_column(ForeignKey("geo_cities.id"))
    location_name: Mapped[str | None] = mapped_column(Text)
    location_precision: Mapped[str] = mapped_column(String(16))
    geom = mapped_column(Geometry("POINT", srid=4326, spatial_index=False), nullable=True)
    actors: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # Evidence counts, recomputed from event_sources (see repositories.events.refresh_evidence).
    n_articles: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    n_domains: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    n_independent: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProviderEvent(Base):
    """One provider event record as received (GDELT: one row of the Events export). Provenance for `events`."""

    __tablename__ = "provider_events"
    __table_args__ = (Index("ix_provider_events_event_id", "event_id"),)

    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    provider_event_id: Mapped[str] = mapped_column(Text, primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("events.id", ondelete="CASCADE"))
    ingestion_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ingestion_runs.id", ondelete="SET NULL"))
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    event_date: Mapped[date] = mapped_column(Date)
    event_code: Mapped[str] = mapped_column(String(4))
    is_root: Mapped[bool] = mapped_column(Boolean)
    quad_class: Mapped[int | None] = mapped_column(SmallInteger)
    goldstein: Mapped[float | None] = mapped_column(Float)
    num_mentions: Mapped[int | None] = mapped_column(Integer)
    num_sources: Mapped[int | None] = mapped_column(Integer)
    num_articles: Mapped[int | None] = mapped_column(Integer)
    avg_tone: Mapped[float | None] = mapped_column(Float)
    actor1_name: Mapped[str | None] = mapped_column(Text)
    actor1_country: Mapped[str | None] = mapped_column(String(3))
    actor2_name: Mapped[str | None] = mapped_column(Text)
    actor2_country: Mapped[str | None] = mapped_column(String(3))
    geo_type: Mapped[int] = mapped_column(SmallInteger)
    geo_name: Mapped[str | None] = mapped_column(Text)
    geo_fips: Mapped[str | None] = mapped_column(String(4))
    geo_adm1: Mapped[str | None] = mapped_column(String(16))
    geo_feature_id: Mapped[str | None] = mapped_column(Text)
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    source_url: Mapped[str | None] = mapped_column(Text)


class EventSource(Base):
    """An article that reports an event. `source_role`: the record's own source URL, or a later mention."""

    __tablename__ = "event_sources"
    __table_args__ = (
        CheckConstraint("source_role IN ('first_report', 'mention')", name="source_role"),
        Index("ix_event_sources_article_id", "article_id"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("events.id", ondelete="CASCADE"), primary_key=True)
    article_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True)
    source_role: Mapped[str] = mapped_column(String(16))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The provider's confidence (0-100) that the article describes the event; GDELT mentions only.
    provider_confidence: Mapped[int | None] = mapped_column(SmallInteger)
