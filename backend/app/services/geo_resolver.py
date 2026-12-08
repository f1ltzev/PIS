"""Match provider place mentions to the map's geography IDs (plan, Stage D).

Order: provider country code → map country; provider admin-1 code → map region; for city-level
mentions, a map city with the same name within MAX_CITY_KM. Anything that does not match
cleanly stays at the broader level that did match; nothing is guessed.
"""
import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import GeoCity, GeoCountry, GeoRegion

MAX_CITY_KM = 30.0
_NON_ALNUM = re.compile(r"[^0-9a-zа-я]+")


def norm_name(s: str | None) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s.casefold().replace("ё", "е"))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return _NON_ALNUM.sub(" ", s).strip()


def km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


@dataclass(frozen=True, slots=True)
class City:
    id: str
    region_id: str | None
    lat: float
    lon: float


@dataclass(frozen=True, slots=True)
class Resolved:
    precision: str
    name: str | None
    fips_country: str | None
    fips_adm1: str | None
    country_id: str | None
    region_id: str | None
    city_id: str | None
    point: tuple[float, float] | None  # (lon, lat), city-level mentions only


class GeoIndex:
    def __init__(self, countries: dict[str, list[str]], regions: list[tuple[str, str, list[str]]], cities: list[tuple[str, str, str | None, list[str], float, float]]):
        self.country_by_fips: dict[str, str] = {}
        for cid, codes in countries.items():
            for code in codes:
                self.country_by_fips[code] = cid
        self.regions_by_fips: dict[str, set[str]] = defaultdict(set)
        self.region_country: dict[str, str] = {}
        for rid, cid, codes in regions:
            self.region_country[rid] = cid
            for code in codes:
                self.regions_by_fips[code].add(rid)
        # (country, normalized name) → cities
        self.cities: dict[tuple[str, str], list[City]] = defaultdict(list)
        for ciid, cid, rid, names, lat, lon in cities:
            city = City(ciid, rid, lat, lon)
            for n in {norm_name(x) for x in names} - {""}:
                self.cities[(cid, n)].append(city)

    @classmethod
    def load(cls, session: Session) -> "GeoIndex":
        countries = {r.id: r.fips for r in session.execute(select(GeoCountry.id, GeoCountry.fips))}
        regions = [(r.id, r.country_id, r.fips) for r in session.execute(select(GeoRegion.id, GeoRegion.country_id, GeoRegion.fips))]
        cities = [(r.id, r.country_id, r.region_id, r.names, r.lat, r.lon)
                  for r in session.execute(select(GeoCity.id, GeoCity.country_id, GeoCity.region_id, GeoCity.names, GeoCity.lat, GeoCity.lon))]
        if not countries:
            raise RuntimeError("geography tables are empty: run `python -m workers.seed_geography` first")
        return cls(countries, regions, cities)

    def _city(self, country_id: str, name: str | None, lat: float | None, lon: float | None) -> City | None:
        if lat is None or lon is None or not name:
            return None
        key = norm_name(name.split(",", 1)[0])
        best, best_km = None, MAX_CITY_KM
        for c in self.cities.get((country_id, key), ()):
            d = km(lat, lon, c.lat, c.lon)
            if d <= best_km:
                best, best_km = c, d
        return best

    def resolve(self, loc: dict) -> Resolved:
        precision = loc.get("precision") or "unknown"
        fips_c, fips_a = loc.get("fips"), loc.get("adm1")
        name, lat, lon = loc.get("name"), loc.get("lat"), loc.get("lon")
        country = self.country_by_fips.get(fips_c) if fips_c else None
        region = city = None
        point = None
        if country and precision in ("admin1", "city"):
            candidates = {r for r in self.regions_by_fips.get(fips_a, ()) if self.region_country[r] == country} if fips_a and fips_a != fips_c else set()
            if precision == "city":
                c = self._city(country, name, lat, lon)
                if c and (not candidates or c.region_id in candidates):
                    city = c
                    region = c.region_id
            if region is None and len(candidates) == 1:
                region = next(iter(candidates))
        if precision == "city" and lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180 and (lat, lon) != (0.0, 0.0):
            point = (lon, lat)
        return Resolved(precision, name, fips_c, fips_a, country, region, city.id if city else None, point)
