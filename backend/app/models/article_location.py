import uuid
from datetime import datetime

from geoalchemy2 import Geometry
from sqlalchemy import DateTime, ForeignKey, Index, SmallInteger, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ArticleLocation(Base):
    """A place mentioned in an article, matched to the map's geography.

    A mention is not an event location. `precision` says what the provider identified:
    country, admin1 or city. `geom` is set only for city-level mentions (the provider's
    geocoded point for that place); country- and admin1-level mentions have no point,
    because their provider coordinates are only centroids.
    """

    __tablename__ = "article_locations"
    __table_args__ = (
        Index("ix_article_locations_country_seen", "country_id", "seen_at"),
        Index("ix_article_locations_region_seen", "region_id", "seen_at"),
        Index("ix_article_locations_city_seen", "city_id", "seen_at"),
        Index("ix_article_locations_seen", "seen_at"),
        Index("ix_article_locations_geom", "geom", postgresql_using="gist"),
    )

    article_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True)
    idx: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    precision: Mapped[str] = mapped_column(String(16))
    name: Mapped[str | None] = mapped_column(Text)
    fips_country: Mapped[str | None] = mapped_column(String(4))
    fips_adm1: Mapped[str | None] = mapped_column(String(16))
    country_id: Mapped[str | None] = mapped_column(ForeignKey("geo_countries.id"))
    region_id: Mapped[str | None] = mapped_column(ForeignKey("geo_regions.id"))
    city_id: Mapped[str | None] = mapped_column(ForeignKey("geo_cities.id"))
    geom = mapped_column(Geometry("POINT", srid=4326, spatial_index=False), nullable=True)
    # Copied from the article so time-window queries use one index.
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
