from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt
from app.services.taxonomy import SOURCE_CLASSES

ACCESS_METHODS = ("api", "rss", "bulk_download", "manual_reference")
AUTH_TYPES = ("none", "api_key", "app_name", "oauth")


class SourceRegistry(CreatedAt, Base):
    """One connector feed, with its terms and freshness thresholds (plan v1.1, sections 19.9, 24).

    Rows are synced from the manifest in app.sources.registry; `enabled` may be changed by an
    operator. Run health (last success / error, freshness) is computed from ingestion_runs by
    (provider, feed), so it is never stored twice.
    """

    __tablename__ = "source_registry"
    __table_args__ = (
        CheckConstraint(f"source_class IN {SOURCE_CLASSES}", name="source_class"),
        CheckConstraint(f"access_method IN {ACCESS_METHODS}", name="access_method"),
        CheckConstraint(f"authentication_type IN {AUTH_TYPES}", name="authentication_type"),
        CheckConstraint("delayed_after_s > 0 AND stale_after_s >= delayed_after_s", name="thresholds"),
        UniqueConstraint("provider", "feed", name="uq_source_registry_provider_feed"),
    )

    source_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32))
    feed: Mapped[str] = mapped_column(String(32))
    display_name: Mapped[str] = mapped_column(Text)
    provider_type: Mapped[str] = mapped_column(String(32))
    source_class: Mapped[str] = mapped_column(String(32))
    base_url: Mapped[str] = mapped_column(Text)
    documentation_url: Mapped[str | None] = mapped_column(Text)
    terms_url: Mapped[str | None] = mapped_column(Text)
    license_name: Mapped[str | None] = mapped_column(Text)
    attribution_text: Mapped[str | None] = mapped_column(Text)
    access_method: Mapped[str] = mapped_column(String(24))
    authentication_type: Mapped[str] = mapped_column(String(16))
    supported_categories: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    coverage_geographies: Mapped[list] = mapped_column(JSONB, server_default=text("'[\"global\"]'::jsonb"))
    polling_interval_s: Mapped[int] = mapped_column(Integer)
    delayed_after_s: Mapped[int] = mapped_column(Integer)
    stale_after_s: Mapped[int] = mapped_column(Integer)
    retention_policy: Mapped[str | None] = mapped_column(Text)
    known_reporting_gaps: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
