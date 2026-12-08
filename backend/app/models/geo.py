"""Geography identity: the map's own IDs (Natural Earth), not geometry.

The browser draws the shapes; the backend only needs to know which IDs exist and which
provider codes point at them. Loaded from backend/seed/geography.json.
"""
from sqlalchemy import Float, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class GeoCountry(Base):
    __tablename__ = "geo_countries"

    id: Mapped[str] = mapped_column(String(8), primary_key=True)  # ADM0_A3, e.g. UKR
    name: Mapped[str] = mapped_column(Text)
    fips: Mapped[list[str]] = mapped_column(ARRAY(String(4)))  # FIPS 10-4 codes used by GDELT


class GeoRegion(Base):
    __tablename__ = "geo_regions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # adm1_code, e.g. UKR-285
    country_id: Mapped[str] = mapped_column(ForeignKey("geo_countries.id"), index=True)
    name: Mapped[str] = mapped_column(Text)
    fips: Mapped[list[str]] = mapped_column(ARRAY(String(16)))


class GeoCity(Base):
    __tablename__ = "geo_cities"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)  # NE_ID
    country_id: Mapped[str] = mapped_column(ForeignKey("geo_countries.id"), index=True)
    region_id: Mapped[str | None] = mapped_column(ForeignKey("geo_regions.id"), index=True)
    names: Mapped[list[str]] = mapped_column(ARRAY(Text))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
