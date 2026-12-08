import uuid
from datetime import datetime

from geoalchemy2 import Geometry
from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt
from app.services.taxonomy import EVIDENCE_STATES, HAZARD_TYPES, LOCATION_PRECISIONS, SOURCE_CLASSES


class Hazard(CreatedAt, Base):
    """A natural-hazard record from an official feed (plan v1.1, section 19.2): one row per
    provider event, updated in place as the provider revises it.

    Kept apart from `events` (news-derived, country-bound): a hazard can be at sea, its status
    comes from the issuing agency, and its measurements carry units. Records of the same quake
    from two providers stay separate rows, each labelled with its own source class.
    """

    __tablename__ = "hazards"
    __table_args__ = (
        UniqueConstraint("provider", "provider_event_id", name="uq_hazards_provider_event"),
        CheckConstraint(f"hazard_type IN {HAZARD_TYPES}", name="hazard_type"),
        CheckConstraint(f"source_class IN {SOURCE_CLASSES}", name="source_class"),
        CheckConstraint(f"evidence_status IN {EVIDENCE_STATES}", name="evidence_status"),
        CheckConstraint(f"location_precision IN {LOCATION_PRECISIONS}", name="location_precision"),
        CheckConstraint("alert_level IS NULL OR alert_level IN ('green', 'yellow', 'orange', 'red')", name="alert_level"),
        CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name="interval"),
        Index("ix_hazards_last_activity", "last_activity_at"),
        Index("ix_hazards_type_activity", "hazard_type", "last_activity_at"),
        Index("ix_hazards_country", "country_id"),
        Index("ix_hazards_geom", "geom", postgresql_using="gist"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    provider: Mapped[str] = mapped_column(String(32))
    provider_event_id: Mapped[str] = mapped_column(String(96))
    hazard_type: Mapped[str] = mapped_column(String(32))
    provider_event_type: Mapped[str] = mapped_column(String(64))
    source_class: Mapped[str] = mapped_column(String(32))
    evidence_status: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # NULL while the provider reports the event as ongoing; equal to started_at for instant events.
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # max(started, ended, source update): what the time filter uses.
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    geom = mapped_column(Geometry("POINT", srid=4326, spatial_index=False), nullable=True)
    bbox: Mapped[list | None] = mapped_column(JSONB)  # [minLon, minLat, maxLon, maxLat] when the provider gives an area
    location_precision: Mapped[str] = mapped_column(String(32))
    location_name: Mapped[str | None] = mapped_column(Text)
    country_id: Mapped[str | None] = mapped_column(ForeignKey("geo_countries.id"))
    alert_level: Mapped[str | None] = mapped_column(String(8))
    magnitude: Mapped[float | None] = mapped_column(Float)
    magnitude_unit: Mapped[str | None] = mapped_column(String(32))
    # Typed, source-specific measurements with units (depth_km, wind_kmh, mag_type, ...).
    measurements: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    sources: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))  # [{id, url}] cited by the provider
    n_sources: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    raw: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
