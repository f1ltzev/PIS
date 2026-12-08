# API contracts

All endpoints are under `/api/v1`. Interactive documentation: http://127.0.0.1:8000/docs.
Every response carries `X-Request-ID` (taken from the request header when valid, otherwise generated).

## Implemented

### `GET /api/v1/health`

Backend, database (with PostGIS version) and Redis status. `200` when all dependencies are
reachable, `503` otherwise. Failure details are limited to the error type; connection strings
and credentials are never returned.

```json
{
  "status": "ok",
  "app": "PIS backend",
  "version": "0.1.0",
  "env": "development",
  "time": "2026-12-08T07:07:26.509803Z",
  "checks": {
    "database": {"status": "ok", "latency_ms": 5.9, "detail": "postgis 3.5.2"},
    "redis": {"status": "ok", "latency_ms": 0.8, "detail": null}
  }
}
```

### `GET /api/v1/map/coverage`

Articles that mention each place in a time window. Counts are distinct articles, not events.

| Parameter | Rule |
|---|---|
| `country_id` | optional, `^[A-Z0-9]{3}$`; without it the response is per country |
| `hours` | 1–168, default 24 |

Without `country_id`: `{"level": "planet", "total", "countries": [{"id": "USA", "n": 2213}, ...], "meta"}`.

With `country_id`:

```json
{
  "level": "country", "country_id": "UKR", "region_id": null,
  "total": 360, "country_only": 278,
  "regions": [{"id": "UKR-4826", "n": 122}],
  "points": [{"city_id": "1159151495", "region_id": "UKR-4826", "name": "Kyiv, Kyyiv, Misto, Ukraine",
              "lon": 30.5147, "lat": 50.4353, "n": 73, "matched": true}],
  "points_truncated": false,
  "meta": {"generated_at": "...", "window": {"hours": 24, "since": "...", "until": "...", "latest_data_at": "..."},
           "source": "GDELT 2.0 GKG", "unit": "articles_mentioning"}
}
```

`points` holds city-level mentions only (at most 300): on the map city when `matched`, else at
the provider's point for that place. `country_only` counts articles that name the country but
no region in it.

### `GET /api/v1/articles`

Newest articles mentioning a place, with identical headlines from different sites collapsed
(`copies`). Metadata only.

| Parameter | Rule |
|---|---|
| `country_id` | optional; required with `region_id` / `city_id` |
| `region_id` | `^[A-Za-z0-9+?_-]{2,32}$`, must belong to the country |
| `city_id` | `^[0-9]{1,16}$`, must belong to the country |
| `hours` | 1–168, default 24 |
| `limit`, `offset` | 1–50 (default 20), 0–1000 |

Item: `id, title, url, domain, language, seen_at, published_at (null for GDELT), copies,
places (up to 3 names), precision (city | admin1 | country)`.

Errors: 404 for an unknown country, or a region/city outside the country; 422 for malformed
parameters. Both endpoints are cached for 60 s.

### `GET /api/v1/map/events`

Compact event features for the map. Events come from GDELT 2.0 Events (automatic coding) and are
grouped into canonical events; see `docs/data-sources.md`.

| Parameter | Rule |
|---|---|
| `country_id` | optional; without it the response is per country |
| `region_id` | optional, requires `country_id` |
| `category` | comma-separated: `conflict, protest, coercion, tension, aid` |
| `bbox` | `minLon,minLat,maxLon,maxLat`, requires `country_id`; keeps city points inside it |
| `zoom` | accepted, does not change the result |
| `hours` | 1-168, default 24 (on `last_seen_at`, the latest report) |
| `limit` | 1-500, default 300 |

Without `country_id`: `{"level": "planet", "total", "countries": [{"id", "n", "conflict", "corroborated"}], "meta"}`.

With `country_id`:

```json
{
  "level": "country", "country_id": "PAK", "region_id": null,
  "total": 31, "country_only": 0, "truncated": false,
  "items": [{"id": "a723f23c-...", "title": "Fighting in Islamabad, Islamabad, Pakistan",
             "category": "conflict", "event_type": "fight", "status": "corroborated",
             "location_precision": "city", "geometry": {"type": "Point", "coordinates": [73.1647, 33.7019]},
             "country_id": "PAK", "region_id": "PAK-1110", "city_id": "1159150645",
             "location_name": "Islamabad, Islamabad, Pakistan", "n_independent": 3,
             "last_seen_at": "2026-12-08T08:00:00Z"}],
  "meta": {"generated_at": "...", "window": {...}, "source": "GDELT 2.0 Events (automatic coding)", "unit": "events"}
}
```

`items` holds drawable events only, most corroborated first: city-level events with a point (at
the map city when matched, else the provider's point) and region-level events with a map region
(`geometry: null`, drawn at the region). Events known only by country are counted in
`country_only` and never drawn.

### `GET /api/v1/events`

Same filters as above plus `city_id`, `status` (comma-separated `reported, corroborated,
disputed, resolved`), `limit` 1-50 and `offset` 0-1000. Items: `id, title, category, event_type,
status, event_date, country_id, region_id, city_id, location_name, location_precision,
n_articles, n_independent, first_seen_at, last_seen_at`. Most corroborated first.

### `GET /api/v1/events/{event_id}`

An item plus `summary` (null, nothing generated), `cameo_root`, `actors` (as coded by GDELT),
`n_domains`, `geometry`, `status_reason` (why the status was assigned, from the source counts),
`provider`, `provider_records` and `provider_event_codes`. 404 for an unknown ID.

### `GET /api/v1/events/{event_id}/sources`

`{"event_id", "total", "items": [{"article_id", "title", "url", "domain", "language", "role",
"seen_at", "published_at", "provider_confidence", "copy_group"}]}`, at most `limit` (1-100,
default 50). `role` is `first_report` (the URL of a GDELT event record) or `mention` (a later
article GDELT linked to it). `title` is null while only the URL is known. Sources with the same
`copy_group` carry the same headline and count as one independent source.

### `POST /api/v1/research/query`

Retrieval of stored evidence, plus an opt-in AI summary of that evidence. No connector call,
no free-form SQL; the model never sees anything but the evidence set.

```json
{"query": "airstrikes Afghanistan", "geography": {"type": "country", "id": "PAK"},
 "time_range": "last_24_hours", "language": "ru", "limit": 10, "synthesize": false}
```

`geography.type`: `planet | country | region | city`; region and city also need `country_id`.
`time_range`: `last_24_hours | last_7_days | last_30_days`. Words naming an event category
(English or Russian) select event categories; other words are matched as prefixes against
article titles (English category words too, when other words are present).

Response: `request_id, generated_at, query, parsed {terms, categories}, geography, time_range,
coverage {since, until, data_from, data_until}, answer, answer_status, findings, uncertainty,
missing, synthesis, related_event_ids, evidence {articles, articles_total, events, events_total},
limitations [{code, message}]`. Articles belong to a place when they mention it or report an
event located there. Empty results are returned as empty lists with `no_articles` /
`no_events` limitations.

AI synthesis (`synthesize: true`, phase 7):

* `answer_status`: `not_requested` (default) · `not_configured` (no model key on the server) ·
  `no_evidence` (nothing retrieved, the model is not called) · `generated` · `partial` (some
  findings were dropped) · `unsupported` (nothing cited real evidence; answer withheld) ·
  `failed` (provider error or invalid reply). Only `generated` and `partial` carry an answer.
* The model gets at most 12 articles and 12 events, labelled `A1..` and `E1..` in the order of
  `evidence.articles` / `evidence.events`: headlines, domains, dates and event codes/counts only,
  never URLs. `answer` cites labels inline (`[E1]`); every item of `findings` is
  `{text, sources: [{label, kind: "article"|"event", id}]}`.
* Findings that cite no existing label are removed and stored in `review_items`
  (`unsupported_ai_claim`, status `open`) for human review; citations to unknown labels are
  stripped from `answer`.
* `synthesis {provider, model, prompt_version, evidence_version, evidence_items, cached,
  dropped_findings, input_tokens, output_tokens}`. Results are cached in Redis by evidence
  version + model + prompt version (`LLM_CACHE_TTL_S`, 24 h); failures are not cached.
* Limitations gain `no_ai` | `ai_not_configured` | `ai_no_evidence` | `ai_failed` |
  `ai_unsupported` | `ai_summary`, and `ai_dropped` when findings were removed.

### `GET /api/v1/sources`

Every registered source: `source_id, display_name, provider, feed, source_class, provider_type,
enabled, freshness, last_success_at, last_failure_at, last_run_failed, polling_interval_s,
delayed_after_s, stale_after_s, access_method, authentication_type, supported_categories,
coverage_geographies, documentation_url, terms_url, license_name, attribution_text,
known_reporting_gaps, notes`. Error messages are not exposed. Cached 30 s.

### `GET /api/v1/map/hazards`

`hours` (1–168, default 24), `type` (csv of hazard types), `bbox`, `limit` (≤ 500). Points of
records active in the window (ongoing ones always), most severe alert first:
`{meta {generated_at, window, sources}, total, truncated, latest_at, items: [{id, provider,
hazard_type, source_class, evidence_status, alert_level, title, magnitude, magnitude_unit,
location_precision, geometry, started_at, last_activity_at, active}]}`. 422 for an unknown type
or a bad bbox. Cached 60 s.

### `GET /api/v1/hazards/{hazard_id}`

One record with `provider_event_id, provider_event_type, url, ended_at, source_updated_at, bbox,
location_name, country_id, measurements, sources, n_sources`, and from the registry
`source_name, attribution, terms_url, known_reporting_gaps`. 404 when unknown.

## Planned (not implemented yet)

| Endpoint | Phase |
|---|---|
| `GET /geographies/countries`, `/{country_id}/regions`, `/{country_id}/cities` | later (the map already has the geometry) |
| Review queue API (`review_items` is written, not yet exposed) | later |

See `PIS_Unified_Local_Backend_Implementation_Plan.md` sections 7 and 12 for the target contracts.
