# PIS architecture

One repository, two independently running applications.

| Part | Stack | Runs as |
|---|---|---|
| Frontend (map) | Vite, vanilla JS, D3, SVG, TopoJSON | `npm run dev` → http://localhost:5173 |
| Backend (data) | Python 3.12+, FastAPI, SQLAlchemy 2, Alembic | `uv run python -m uvicorn app.main:app` → http://127.0.0.1:8000 |
| Database | PostgreSQL 17 + PostGIS 3.5 | Docker, `127.0.0.1:5432` |
| Cache / jobs | Redis 7 | Docker, `127.0.0.1:6379` |

The browser renders the map locally. The backend never parses TopoJSON, projects geometry,
hit-tests, zooms or pans. It ingests sources, keeps provenance and serves compact JSON.

```
External sources → ingestion → normalization → deduplication → event resolution →
geographic matching → evidence retrieval → (later) optional AI synthesis → compact API → SVG layer-data
```

## Events, event layer and research (phases 4-6, done)

* **Events.** `workers/scheduler.py` ingests GDELT Events + Mentions after the article feeds
  (`GdeltEventsConnector`, persisted by `EventPersister` through the shared `run_ingestion`).
  Tables: `provider_events` (raw records, provenance), `events` (canonical, with evidence
  counts and status), `event_sources` (event ↔ article). Article stubs created for event
  sources are completed by the GKG ingestion (`records_updated`), and recent events' evidence
  is refreshed after each tick.
* **API.** `/map/events` (compact features, at most 300, bbox), `/events`, `/events/{id}`
  (with `status_reason`), `/events/{id}/sources`, all bounded; lists cached 60 s.
* **Event layer.** `src/events/` (state, controller, render) and `src/api/events.js`. Diamonds in
  their own group inside `layer-data`, above the news circles: one per place, colour = category,
  filled = corroborated. Constant screen size through the same `--k` variable. Hit-tested in
  screen space by `main.js` before the map shapes; clicking opens the place's events, and an
  event card with its sources, in the panel (tabs "Events" / "Mentions"). Same fetch policy as
  the news layer; the category filter refetches the list and filters markers locally.
* **Research.** `POST /research/query` (`app/services/research.py`): deterministic parsing,
  title search with prefix matching, event retrieval by category/geography/time, structured
  limitations, `answer: null`. The panel's search field queries the selected place and window.

## Plan v1.1 foundation and release A hazards (done)

* **Model.** `events.source_class` and the seven evidence states (migration 0005);
  `source_registry` + manifest (`app/sources/registry.py`) with per-source freshness thresholds;
  freshness computed from `ingestion_runs` (`GET /sources`, `python -m workers.sources`);
  controlled taxonomies in `app/services/taxonomy.py` (source classes, evidence states, location
  precision, freshness, hazard types).
* **Hazards.** `app/connectors/hazards/` (USGS GeoJSON, GDACS RSS, NASA EONET), shared snapshot
  connector and HTTP client with retries and size limits; `hazards` table (migration 0006),
  upserted by `repositories/hazards.py` (a row changes only when the provider revised it); run by
  the scheduler after GDELT and by `python -m workers.ingestion hazards`; one failing feed does not
  stop the others. API `/map/hazards`, `/hazards/{id}`.
* **Hazard layer.** `src/hazards/layer.js`: group `hazards-g` at the bottom of `layer-data`.
  Shape = source class (ring / triangle / square), colour = hazard family, thick outline =
  orange/red alert, dashed = ended. All points on the planet; in a country view only the
  country's surroundings are drawn (each marker is restyled on every zoom step; the full set made
  country zooms ~50% more expensive in style work). Panel tab "Hazards" (points inside the
  country's outline, toggle, card with measurements, units and attribution).

## AI synthesis (phase 7, done)

* **Provider.** Anthropic Claude through the Messages API with plain httpx
  (`app/llm/anthropic.py`); the official SDK needs a compiled extension that this machine's
  application control blocks. `app/llm/base.py` is the provider-independent contract,
  `app/llm/fake.py` the test double. Settings: `ANTHROPIC_API_KEY` (secret, only in the
  gitignored `backend/.env`, never logged or returned), `ANTHROPIC_MODEL`
  (default `claude-sonnet-5-5`), `LLM_TIMEOUT_S`, `LLM_MAX_TOKENS`, `LLM_CACHE_TTL_S`.
* **Synthesis** (`app/services/synthesis.py`): bounded, labelled evidence; headlines are
  sanitised and fenced as untrusted data; strict JSON reply; findings without a valid citation
  are dropped and queued in `review_items` (migration 0004); Redis cache keyed by evidence
  version, model and prompt version. No key or no evidence → no call.
* **UI.** The research results show a "Draw a conclusion" button (opt-in, one call); the
  answer's `[A1]` / `[E1]` citations link to the article and open the event card, and the block
  is marked as AI-generated.

## Map integration (done)

The map shows GDELT news mentions through the existing UI, without changing how it draws
geography:

* **Backend.** `article_locations` stores each place mention matched to the map's own IDs
  (`geo_countries`, `geo_regions`, `geo_cities`, seeded from `backend/seed/geography.json`).
  `GET /api/v1/map/coverage` and `GET /api/v1/articles` serve compact, bounded results,
  cached 60 s in Redis. `workers/scheduler.py` ingests both GDELT feeds every 15 minutes and
  resolves places.
* **Frontend.** `src/api/` (fetch with timeout, cancellation, shape checks) and `src/news/`
  (state, controller, rendering). Markers go into the reserved `layer-data` group; the panel's
  former "Data & observations" placeholder shows the news section. `main.js` only passes the
  current geography on render, sets one CSS variable (`--k`) per zoom frame and adds counts to
  the hover tooltip.
* **Fetch policy.** Requests only when the selected country/region/city or the time window
  changes, never during pan/zoom; obsolete requests are aborted; results are reused for 60 s;
  the current view refreshes every 5 minutes. Without the backend the map works and the panel
  says the news is unavailable.
* **What is drawn.** Amber marks data, cyan marks the interface. A dashed ring at a country's
  or region's label point is a symbol for "articles about this area" (the 60 most mentioned
  countries on the planet view). Solid dots are city-level mentions: on the map city when
  matched, otherwise at GDELT's point for that place. Country- and region-level mentions never
  become points.

## Milestone 1 (done)

* `backend/`: FastAPI app, JSON logs with request IDs, `GET /api/v1/health`.
* `infra/docker-compose.yml`: PostGIS and Redis, local ports only, health checks, volumes.
* Alembic migration `0001`: `sources`, `articles`, `ingestion_runs`.
* GDELT 2.0 GKG connector with a manual ingestion command, deduplication and checkpoints.
* The frontend is unchanged.

## Backend layout

```
backend/
  app/main.py                 FastAPI app factory
  app/api/                    routers (/api/v1/...)
  app/core/                   settings, database engine, redis, logging
  app/models/                 SQLAlchemy models
  app/repositories/           SQL for inserts and checkpoints
  app/services/ingestion.py   run lifecycle, shared by all connectors
  app/services/normalize.py   URL / title normalization and hashes
  app/connectors/base.py      connector contract
  app/connectors/gdelt/       GDELT GKG and Events/Mentions: listing, download, parsing
  app/services/taxonomy.py    event categories from CAMEO roots
  app/repositories/events.py  event grouping, sources, evidence (write side)
  app/repositories/event_queries.py  event map/list/detail queries
  app/services/research.py    research query parsing and retrieval
  app/services/synthesis.py   AI summary over the retrieved evidence (phase 7)
  app/llm/                    LLM contract, Anthropic adapter (httpx), test fake
  app/sources/registry.py     source manifest, registry sync, freshness
  app/connectors/hazards/     USGS, GDACS, EONET connectors
  app/repositories/hazards.py, hazard_queries.py  hazard upsert and map/detail queries
  workers/sources.py          sync the registry and print freshness
  app/services/geo_resolver.py  place mention → map country/region/city
  app/services/geo_processing.py  resolution stage, batched
  app/repositories/news.py    map queries (coverage, article lists)
  app/api/routes/map.py       /map/coverage, /articles
  workers/ingestion.py        CLI for one ingestion pass (+ resolution)
  workers/scheduler.py        ingestion every 15 minutes
  workers/seed_geography.py   load map geography IDs
  scripts/build_geography_seed.py  public/data + raw/ → seed/geography.json
  migrations/                 Alembic
  tests/                      pytest (unit + PostgreSQL integration)
```

## Ingestion guarantees

* Each batch (one GDELT 15-minute slot) is committed together with the run's cursor.
  A crash or provider failure never loses committed data and never moves the checkpoint past it.
* Duplicates are rejected by unique constraints: `(provider, provider_record_id)` and
  `(provider, url_hash)` where `url_hash` is SHA-256 of the normalized URL. Rerunning is safe,
  including two runs at once.
* A failed run is recorded as `failed` (nothing committed) or `partial`, with the error message.
  A run left `running` for over an hour (killed process) is marked `abandoned` by the next run.
* Each run processes at most `GDELT_MAX_SLOTS_PER_RUN` slots (default 8 = 2 hours) and catches
  up over following runs.

## Windows notes

On this development machine, Windows application control blocks some compiled Python modules
and the `.exe` launchers that uv creates in `.venv\Scripts`. Therefore:

* the PostgreSQL driver is **pg8000** (pure Python), not psycopg; on Linux, psycopg can be used
  by changing `DATABASE_URL` to `postgresql+psycopg://...` and adding the dependency;
* SQLAlchemy is built from source without its Cython extensions (`[tool.uv]` in `pyproject.toml`);
* tools are started with `python -m <tool>` (`python -m uvicorn`, `python -m alembic`,
  `python -m pytest`) instead of their `.exe` launchers.

Use `127.0.0.1`, not `localhost`, in connection URLs: Docker publishes the ports on IPv4 only,
and `localhost` resolves to IPv6 first, which adds a ~2 s timeout to every new connection.

## Deferred (by design)

A review queue UI/API (items are only written for now). `disputed` / `resolved` evidence states
need sources that report contradictions or follow-ups. Celery/ARQ, Kafka, OpenSearch and vector
databases are not used.
