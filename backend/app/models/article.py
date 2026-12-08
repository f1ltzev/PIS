import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt


class Article(CreatedAt, Base):
    """One source article/report record. Metadata only: article text is not stored."""

    __tablename__ = "articles"
    __table_args__ = (
        # Provider record IDs, where they exist. NULLs are distinct, so records without an ID are not affected.
        UniqueConstraint("provider", "provider_record_id"),
        # Normalized-URL deduplication. The hash keeps the index small; full URLs can exceed B-tree limits.
        UniqueConstraint("provider", "url_hash"),
        CheckConstraint("char_length(url_hash) = 64", name="url_hash_len"),
        Index("ix_articles_published_at", "published_at"),
        Index("ix_articles_provider_seen_at", "provider_seen_at"),
        Index("ix_articles_content_hash", "content_hash"),
        Index("ix_articles_source_id", "source_id"),
        Index("ix_articles_geo_pending", "provider_seen_at", postgresql_where=text("geo_resolved_at IS NULL")),
        # Title is the only text field retained and searchable.
        Index("ix_articles_title_fts", func.to_tsvector(text("'simple'"), func.coalesce(text("title"), text("''"))), postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    provider: Mapped[str] = mapped_column(String(32))
    provider_record_id: Mapped[str | None] = mapped_column(Text)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sources.id", ondelete="RESTRICT"))
    ingestion_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ingestion_runs.id", ondelete="SET NULL"))
    title: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    url_hash: Mapped[str] = mapped_column(String(64))
    language: Mapped[str | None] = mapped_column(String(16))
    # Only if the provider's terms permit it. Always NULL for GDELT.
    snippet: Mapped[str | None] = mapped_column(Text)
    # When the publisher published it. NULL when the provider does not say (GDELT GKG does not).
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the provider saw/processed it (GDELT: the 15-minute update the record appeared in).
    provider_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When PIS fetched it.
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Hash of the normalized title: groups syndicated copies. Not a uniqueness key.
    content_hash: Mapped[str | None] = mapped_column(String(64))
    raw_metadata: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # When place mentions were matched to the map's geography (NULL: not processed yet).
    geo_resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
