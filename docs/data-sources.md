# Data sources

## Natural Earth (frontend geometry)

Public domain. Admin-0 1:50m, Admin-1 1:10m, populated places 1:10m, built into
`public/data/` by `npm run data`. Its IDs are the PIS geography IDs: country `ADM0_A3`
(e.g. `UKR`), region from `adm1_code` (e.g. `UKR-285`), city from `NE_ID` (string).

## GDELT 2.0 Global Knowledge Graph (backend, milestone 1)

* **What:** one GKG record per news article GDELT processed; a new file every 15 minutes.
  English feed (`lastupdate.txt`) and translated feed (`lastupdate-translation.txt`).
  Roughly 900 English and 2,000 translated articles per slot (observed December 2026).
* **Access:** static files at `https://data.gdeltproject.org/gdeltv2/`. The DOC 2.0 search API
  is not used: it is limited to one request per 5 seconds and returned HTTP 429 during setup;
  GDELT itself directs bulk users to the files.
* **Terms:** GDELT data is open for use with attribution to the GDELT Project. Articles belong
  to their publishers, so PIS stores **metadata only** (`sources.license_policy = metadata_only`):
  URL, page title, timestamps and structured GKG metadata. No article text, quotations or images.
* **Stored per article:** `provider_record_id` (GKGRECORDID), URL and its hash, domain → `sources`,
  title, language, `provider_seen_at`, `retrieved_at`, title hash, and `raw_metadata`:
  locations, themes (≤40), persons and organizations (≤20 each), average tone.
* **Language:** the English feed is recorded as `eng`; translated articles carry GDELT's
  `srclc` source-language code (ISO 639, three letters).

### Caveats that matter for later phases

* **No publication time.** GKG has only the time GDELT processed the article. `published_at`
  stays NULL; `provider_seen_at` holds the processing slot. Nothing is substituted.
* **Location precision.** Each location keeps its GKG type as `precision`: `country`, `admin1`
  or `city`. Country-level coordinates are the country's centroid, not where anything happened.
  About half of the location mentions in the first ingested hour were country-level only, and
  about 18% of articles had no location. Never draw a point from a `country` location.
* **Country codes are FIPS 10-4**, not ISO (`UP` is Ukraine, `UK` is the United Kingdom).
  Mapping to Natural Earth IDs must be an explicit table, not an assumption.
* **Syndication.** The same headline appears on many sites (`content_hash` groups them).
  Copies are not independent corroboration.
* **Mentions are not events.** A location in an article is a mention, not an event location.

### Matching mentions to the map (measured on the first 6,134 articles)

| Step | Rule | Result |
|---|---|---|
| Country | FIPS 10-4 → `ADM0_A3`, from Natural Earth `FIPS_10` plus explicit codes for NOR, ISR, SDS, PSX; the ambiguous `NT` is left unmatched | 99.7% of mentions |
| Region | GKG ADM1 code → Natural Earth `fips` / `fips_alt`; US states via ISO 3166-2 postal codes; a code shared by several regions is used only when a matched city confirms one | 90% of region- and city-level mentions |
| City | same normalized name **and** within 30 km of a Natural Earth city | 51% of city-level mentions; the rest are places outside the 7,324-city set and keep only GDELT's point |

GDELT's own geocoding has errors (e.g. a TV listing matched to a village named "Bali"), and
country-level mentions are often incidental. The interface therefore says "mentions", shows
which places each article names, and never labels them as events.

## GDELT 2.0 Events and Mentions (backend, phase 4)

* **What:** the Events export (`*.export.CSV.zip`, one row per coded event, 61 columns) and the
  Mentions file (`*.mentions.CSV.zip`, one row per article that mentions an event, including
  events from earlier slots), published every 15 minutes with the GKG files. About 1,250 events
  and 2,750 mentions per slot (December 2026).
* **Coding:** CAMEO event codes, actors, and an action location with a type (country, ADM1,
  city/landmark), FIPS country and ADM1 codes, coordinates and a GeoNames-style feature ID.
  This is automatic coding of news text: the type, place and actors are often wrong (in the
  first hour a court report was coded as "fighting", a story about airstrikes in Afghanistan was
  placed in Islamabad).
* **Kept:** event types in `app/services/taxonomy.py` (CAMEO 07 aid, 13 threaten, 14 protest,
  15 force posture, 17 coerce, 18 assault, 19 fight, 20 mass violence), coded from the lead
  paragraph (`IsRootEvent = 1`), with an action location, dated at most 7 days before the slot.
  That is about 105 of 1,250 rows per slot. Web mentions only (mention type 1).
* **Grouping (canonical events):** same CAMEO root, day, provider place (feature ID for
  cities, ADM1 code for regions, the country otherwise) and actor countries → one event. In the
  first hour 336 records became 259 events. Different actors or types stay separate events.
* **Geography:** the action location goes through the same matching as article mentions.
  `geom` only for city-level locations. Records whose country does not match the map are
  skipped and counted (`unmatched_location`).
* **Sources and evidence:** each record's source URL (`first_report`) and every web mention
  (`mention`) is linked through `event_sources`. URLs not yet ingested become article stubs
  (URL and site only) that GKG ingestion completes later. `n_independent` = distinct sites,
  with copies of one headline counted once (`LEAST(distinct domains, distinct headline groups)`);
  `corroborated` when it is at least 2, else `reported`. `disputed` and `resolved` are never
  assigned automatically. In the first hour: 18 of 259 events corroborated.
* **Terms:** as for GKG: metadata only, attribution to the GDELT Project.

## Source registry, classes and freshness (plan v1.1)

Every connector feed is described once in `backend/app/sources/registry.py` (synced into the
`source_registry` table by the scheduler or `python -m workers.sources`): source class, terms,
attribution, coverage and its own freshness thresholds. `GET /api/v1/sources` reports each
source's `fresh | delayed | stale | unavailable | unknown` state, computed from `ingestion_runs`.

Source class (`news_reporting`, `official_measurement`, `official_alert`, `official_record`, ...)
and evidence status (`unverified`, `reported`, `corroborated`, `officially_confirmed`,
`disputed`, `resolved`, `retracted`) are separate fields. Automatic steps only assign
`reported` / `corroborated` to news-derived events and never overwrite the other states.

| Source | Class | Status rule | Poll / delayed / stale |
|---|---|---|---|
| GDELT GKG (2 feeds), GDELT Events | news_reporting | independent sites: 1 → reported, 2+ → corroborated | 15 min / 30 min / 1 h |
| USGS earthquakes | official_measurement | `reviewed` → officially_confirmed, `automatic` → reported, `deleted` → retracted | 15 min / 30 min / 1 h |
| GDACS alerts | official_alert | issued → officially_confirmed, `temporary` → reported | 15 min / 1 h / 4 h |
| NASA EONET | official_record | cited agencies: 1 → reported, 2+ → corroborated | 1 h / 3 h / 12 h |
| NASA FIRMS | official_measurement | registered, **disabled**: needs a MAP_KEY the operator requests | — |
| ReliefWeb | intergovernmental_dataset | registered, **disabled**: needs an approved `appname` | — |

## Natural hazards (release A)

Stored in `hazards`, one row per provider event, updated in place when the provider revises it
(only when a tracked field changes). Controlled `hazard_type` plus the provider's own type;
measurements keep their units (`magnitude` + `magnitude_unit`, `measurements` JSON).

* **USGS** — `summary/2.5_day.geojson` (M2.5+ worldwide, past day; US-only smaller events are not
  in this feed). Epicentre = `approximate_point`; depth in km; magnitude scale (`mww`, `ml`, ...)
  kept. Quarry blasts and other man-made events are skipped. US public domain.
* **GDACS** — the RSS feed `https://www.gdacs.org/xml/rss.xml`. The JSON API
  (`gdacsapi/api/events/geteventlist/...`) is documented but did not answer within 60–90 s on
  2026-12-08 (the MAP endpoint also needs an event type); the RSS carries the same fields in the
  `gdacs:` namespace. Alert level is a model estimate of humanitarian impact. Earthquakes are
  instantaneous even while GDACS keeps the alert current. Centroids of cyclones, floods, droughts
  and fires are `regional_area` (with the provider's bbox). ISO3 country kept when the map knows
  it. Feeds containing a DTD or entity declaration are refused before parsing.
* **NASA EONET v3** — `events?status=all&days=14`. Curated catalogue, not an alert feed; the latest
  track point is drawn, up to 50 track points are kept. Sea ice and water colour are skipped.

Records of the same earthquake from USGS and GDACS stay separate rows, each with its class.
