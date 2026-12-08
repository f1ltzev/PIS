"""GDELT Global Knowledge Graph (GKG 2.1) rows → normalized article records.

One GKG row describes one document. Kept: record ID, URL, domain, page title, processing
time, language, and compact structured metadata (locations with their precision, themes,
people, organizations, tone). Not kept: quotations, amounts, images and other content-derived
fields; PIS stores metadata only.
"""
import html
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

from app.connectors.base import NormalizedArticle
from app.services.normalize import clean_text, normalize_url, sha256, title_hash

N_COLS = 27
# Column positions, GKG 2.1 codebook.
C_ID, C_DATE, C_COLLECTION, C_SOURCE, C_URL = 0, 1, 2, 3, 4
C_THEMES, C_LOCATIONS, C_PERSONS, C_ORGS, C_TONE = 7, 10, 11, 13, 15
C_TRANSLATION, C_EXTRAS = 25, 26
WEB_COLLECTION = "1"

# GKG location types and what they say about precision. Type 1 coordinates are a country centroid.
LOCATION_PRECISION = {"1": "country", "2": "admin1", "3": "city", "4": "city", "5": "admin1"}
_TITLE = re.compile(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", re.S)
MAX_LOCATIONS, MAX_THEMES, MAX_NAMES = 25, 40, 20


def split_rows(text: str) -> list[list[str]]:
    return [line.split("\t") for line in text.split("\n") if line.strip()]


def _float(v: str) -> float | None:
    try:
        return float(v)
    except ValueError:
        return None


def _unique(items, limit: int) -> list:
    seen, out = set(), []
    for it in items:
        if it and it not in seen:
            seen.add(it)
            out.append(it)
            if len(out) == limit:
                break
    return out


def parse_locations(field: str) -> list[dict]:
    """V2EnhancedLocations: type#name#country(FIPS)#adm1#adm2#lat#lon#featureID#offset; ..."""
    out, seen = [], set()
    for entry in field.split(";"):
        p = entry.split("#")
        if len(p) < 8 or (p[0], p[1]) in seen:
            continue
        seen.add((p[0], p[1]))
        out.append({
            "type": int(p[0]) if p[0].isdigit() else None,
            "precision": LOCATION_PRECISION.get(p[0], "unknown"),
            "name": p[1],
            "fips": p[2] or None,  # FIPS 10-4, not ISO: mapping to PIS IDs is a later, explicit step
            "adm1": p[3] or None,
            "lat": _float(p[5]),
            "lon": _float(p[6]),
            "feature_id": p[7] or None,
        })
        if len(out) == MAX_LOCATIONS:
            break
    return out


def _language(feed: str, translation: str) -> str | None:
    """ISO 639-2/3 code as GDELT reports it: the English feed is English; the translated feed says srclc:xxx."""
    if feed == "english":
        return "eng"
    for part in translation.split(";"):
        if part.startswith("srclc:"):
            return part[6:].strip() or None
    return None


def normalize_row(row: list[str], feed: str) -> NormalizedArticle | None:
    if len(row) != N_COLS or row[C_COLLECTION] != WEB_COLLECTION:
        return None
    url = row[C_URL].strip()
    norm = normalize_url(url)
    if not norm or not row[C_ID]:
        return None
    try:
        seen = datetime.strptime(row[C_DATE], "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None
    m = _TITLE.search(row[C_EXTRAS])
    title = clean_text(html.unescape(m.group(1))) if m else None
    domain = (row[C_SOURCE].strip().lower() or urlsplit(norm).hostname or None)
    tone = _float(row[C_TONE].split(",", 1)[0]) if row[C_TONE] else None
    return NormalizedArticle(
        provider_record_id=row[C_ID],
        url=url[:4000],
        url_hash=sha256(norm),
        domain=domain,
        title=title,
        language=_language(feed, row[C_TRANSLATION]),
        published_at=None,  # GKG does not carry the publication time
        provider_seen_at=seen,
        content_hash=title_hash(title),
        raw_metadata={
            "feed": feed,
            "locations": parse_locations(row[C_LOCATIONS]),
            "themes": _unique(row[C_THEMES].split(";"), MAX_THEMES),
            "persons": _unique(row[C_PERSONS].split(";"), MAX_NAMES),
            "organizations": _unique(row[C_ORGS].split(";"), MAX_NAMES),
            "tone": tone,
        },
    )
