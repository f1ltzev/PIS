import uuid

from sqlalchemy import Boolean, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt


class Source(CreatedAt, Base):
    """A publisher as seen through one provider (for GDELT: one web domain)."""

    __tablename__ = "sources"
    __table_args__ = (UniqueConstraint("provider", "domain"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    provider: Mapped[str] = mapped_column(String(32))
    publisher_name: Mapped[str | None] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(String(32))
    # What may be retained from this source. "metadata_only": title, URL, timestamps, provider metadata; no article text.
    license_policy: Mapped[str] = mapped_column(String(32))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
