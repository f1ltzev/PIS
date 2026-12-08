import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt

REVIEW_KINDS = ("unsupported_ai_claim", "conflicting_reports", "high_impact_weak_evidence", "sensitive_record")
REVIEW_STATUSES = ("open", "accepted", "rejected", "closed")


class ReviewItem(CreatedAt, Base):
    """Human review queue (plan v1.1, section 24). Automated steps add items; people decide."""

    __tablename__ = "review_items"
    __table_args__ = (
        CheckConstraint(f"kind IN {REVIEW_KINDS}", name="kind"),
        CheckConstraint(f"status IN {REVIEW_STATUSES}", name="status"),
        Index("ix_review_items_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), server_default=text("'open'"))
    # What the item is about, e.g. "synthesis:<evidence version>" or "event:<uuid>".
    ref: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
