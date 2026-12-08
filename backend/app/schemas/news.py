from datetime import datetime

from pydantic import BaseModel


class Window(BaseModel):
    hours: int
    since: datetime
    until: datetime
    # Most recent provider update stored, whatever the window: tells how fresh the data is.
    latest_data_at: datetime | None


class Meta(BaseModel):
    generated_at: datetime
    window: Window
    source: str = "GDELT 2.0 GKG"
    # Counts are articles that mention a place, not verified events.
    unit: str = "articles_mentioning"


class CountryCount(BaseModel):
    id: str
    n: int


class Point(BaseModel):
    """City-level mentions, aggregated. Located at the map city when matched, else at the provider's point."""

    city_id: str | None
    region_id: str | None
    name: str | None
    lon: float
    lat: float
    n: int
    matched: bool


class PlanetCoverage(BaseModel):
    level: str = "planet"
    total: int
    countries: list[CountryCount]
    meta: Meta


class CountryCoverage(BaseModel):
    level: str = "country"
    country_id: str
    region_id: str | None
    total: int
    # Articles that mention the country but no region in it.
    country_only: int
    regions: list[CountryCount]
    points: list[Point]
    points_truncated: bool
    meta: Meta


class ArticleItem(BaseModel):
    id: str
    title: str | None
    url: str
    domain: str | None
    language: str | None
    seen_at: datetime | None
    published_at: datetime | None
    copies: int  # same headline from other sites in this window (syndication)
    places: list[str]
    precision: str  # most precise mention for this geography: city | admin1 | country


class ArticleList(BaseModel):
    total: int
    items: list[ArticleItem]
    meta: Meta
