# PIS Web Foundation

Interactive planet map prototype for the Planetary Intelligence System: **Planet → Country → Region → City**.
Geography comes from Natural Earth. Events and news mentions come from a separate backend (`backend/`) that ingests GDELT metadata into PostgreSQL and serves it to the map: diamonds for events (colour = category, filled = reported by 2+ independent sources), amber rings and dots for places mentioned in articles, and in the panel an events tab with event cards and their sources, a mentions tab, and a search over stored titles and events with an optional AI summary (Anthropic Claude; set `ANTHROPIC_API_KEY` in `backend/.env`) that cites the records it uses. Natural hazards come from official feeds (USGS earthquakes, GDACS alerts, NASA EONET), drawn with a shape per source class. News-derived events come from GDELT's automatic coding and are unverified. Without the backend the map works and shows no data. See `docs/architecture.md`.

## Run the map

```powershell
npm install
npm run dev
```

Open http://localhost:5173.

## Geodata

The processed data in `public/data/` is built from [Natural Earth](https://www.naturalearthdata.com/) (public domain):

| File | Source |
|---|---|
| `world.json` | Admin-0 countries, 1:50m |
| `country/<ADM0_A3>.json` | Admin-1 states/provinces, 1:10m (simplified) + populated places, 1:10m |
| `index.json` | Country catalogue with region and city counts |

To rebuild it, put these three files in `raw/` and run `npm run data`:
`ne_50m_admin_0_countries.geojson`, `ne_10m_admin_1_states_provinces.geojson`, `ne_10m_populated_places.geojson`
(from `https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/`).

## Structure

- `src/main.js`: map, zoom, routing (`#/<country>/<region>/<city>`), panel, search
- `src/i18n.js`: RU/EN strings
- `src/style.css`: design tokens and layout
- `src/geo.js`, `src/geo.worker.js`: projection and geometry processing (in a Web Worker)
- `scripts/build-data.mjs`: Natural Earth → per-country TopoJSON with levels of detail
- `scripts/bench.mjs`: performance benchmark (`npm run bench`)

The map is drawn in three stacked SVGs (base geography, highlights, labels/cities). The empty `layer-data` group in the highlight layer is reserved for future thematic layers.
Countries, regions and cities have stable IDs (`ADM0_A3`, `adm1_code`, `NE_ID`) and parent links, so later data can attach to them.

## Run the backend

Requires Docker Desktop, Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```powershell
Copy-Item infra\.env.example infra\.env           # then set POSTGRES_PASSWORD
Copy-Item backend\.env.example backend\.env       # same password in both URLs
docker compose -f infra/docker-compose.yml up -d
cd backend
uv sync
uv run python -m alembic upgrade head
uv run python -m workers.seed_geography                  # map geography IDs
uv run python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
uv run python -m workers.scheduler                       # second terminal: GDELT articles + events, then hazards, every 15 min
```

`npm run dev` proxies `/api` to `127.0.0.1:8000` (`vite.config.js`; override with `PIS_API_URL`).

- http://127.0.0.1:8000/docs: API documentation; `GET /api/v1/health`: dependency status.
- `uv run python -m workers.ingestion gdelt --feed all`: one GDELT ingestion pass now: both article feeds, then events (`--feed events` for events only, `--help` for options).
- `uv run python -m workers.ingestion hazards`: one pass of the hazard feeds (USGS, GDACS, NASA EONET; `--source usgs` for one).
- `uv run python -m workers.sources`: sync the source registry and print each source's class and freshness.
- `uv run python -m pytest`: tests (integration tests use the `pis_test` database).

Tools are started with `python -m ...` because Windows application control on the development machine blocks uv's `.exe` launchers; see `docs/architecture.md`.

## Keys

`/` search · `Esc` up one level · `+`/`-` zoom
