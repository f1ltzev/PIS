"""PIS event taxonomy, built from CAMEO root codes (the event coding GDELT uses).

Only event types that describe something happening at a place are kept. Diplomatic statements,
consultations and similar verbal events (CAMEO 01-06, 08-12, 16) are not map events and are
ignored. The mapping is deliberately coarse: GDELT's automatic coding is noisy, and a fine
category would suggest more certainty than the source has.
"""
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class EventType:
    cameo_root: str
    category: str
    event_type: str
    label: str  # English, for deterministic titles


EVENT_TYPES: dict[str, EventType] = {t.cameo_root: t for t in (
    EventType("07", "aid", "provide_aid", "Aid"),
    EventType("13", "tension", "threaten", "Threat"),
    EventType("14", "protest", "protest", "Protest"),
    EventType("15", "tension", "force_posture", "Military posture"),
    EventType("17", "coercion", "coerce", "Coercion"),
    EventType("18", "conflict", "assault", "Assault"),
    EventType("19", "conflict", "fight", "Fighting"),
    EventType("20", "conflict", "mass_violence", "Mass violence"),
)}

CATEGORIES = ("conflict", "protest", "coercion", "tension", "aid")
PRECISIONS = ("country", "admin1", "city")  # what GDELT event geography can give

# --- Plan v1.1, sections 19-24 ----------------------------------------------------------------

# Section 19.1. What kind of source a record comes from. Not an evidence status.
SOURCE_CLASSES = ("official_measurement", "official_alert", "official_record", "intergovernmental_dataset",
                  "academic_research", "news_reporting", "community_report", "commercial_provider")

# Section 20.2. How well an event is established. Automatic steps only assign `reported` and
# `corroborated` (from independent sources); the other states come from an official source,
# a source that reports a contradiction or follow-up, or a person.
EVIDENCE_STATES = ("unverified", "reported", "corroborated", "officially_confirmed", "disputed", "resolved", "retracted")
AUTOMATIC_STATES = ("unverified", "reported", "corroborated")

# Section 20.3. The map shows the coarsest location justified by the source.
LOCATION_PRECISIONS = ("exact_public_location", "approximate_point", "street_or_neighbourhood", "city", "admin2",
                       "admin1", "country", "regional_area", "unknown")

# Section 24. Per-source thresholds decide between these.
FRESHNESS_STATES = ("fresh", "delayed", "stale", "unavailable", "unknown")

# Section 19.2. Controlled hazard taxonomy; the provider's own type is kept next to it.
HAZARD_TYPES = ("earthquake", "tsunami", "volcanic_activity", "tropical_cyclone", "severe_storm", "flood", "flash_flood",
                "wildfire", "drought", "extreme_heat", "extreme_cold", "landslide", "avalanche", "dust_storm",
                "wildfire_smoke", "industrial_accident", "chemical_incident", "radiological_incident", "dam_failure",
                "other_hazard")


def event_type(cameo_root: str) -> EventType | None:
    return EVENT_TYPES.get(cameo_root)
