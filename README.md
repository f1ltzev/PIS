# PIS Web Foundation

Interactive planet map prototype for the Planetary Intelligence System: **Planet → Country → Region → City**.
This is a frontend-only demo. No live data is connected, and every number shown describes the coverage of the demo dataset.

## Run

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
- `scripts/build-data.mjs`: Natural Earth → per-country TopoJSON

Map layers are independent SVG groups (`layer-countries`, `layer-regions`, labels, cities, marks). The empty `layer-data` group is reserved for future thematic layers.
Countries, regions and cities have stable IDs (`ADM0_A3`, `adm1_code`, `NE_ID`) and parent links, so later data can attach to them.

## Keys

`/` search · `Esc` up one level · `+`/`-` zoom
