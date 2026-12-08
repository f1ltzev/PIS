import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

RUN_STATUSES = ("running", "succeeded", "partial", "failed", "abandoned")


class IngestionRun(Base):
    """One execution of a connector. The checkpoint advances only with committed data."""

    __tablename__ = "ingestion_runs"
    __table_args__ = (
        CheckConstraint(f"status IN {RUN_STATUSES}", name="status"),
        Index("ix_ingestion_runs_provider_feed_started", "provider", "feed", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    provider: Mapped[str] = mapped_column(String(32))
    feed: Mapped[str | None] = mapped_column(String(32))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), server_default=text("'running'"))
    records_fetched: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    records_inserted: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    records_updated: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Duplicates and records rejected by validation.
    records_skipped: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    error_message: Mapped[str | None] = mapped_column(Text)
    # Last batch committed by this run (GDELT: a 15-minute slot, YYYYMMDDHHMMSS).
    cursor_or_checkpoint: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
