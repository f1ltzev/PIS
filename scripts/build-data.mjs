// Builds the demo geodata for the PIS interface prototype from Natural Earth.
// Input:  raw/ne_50m_admin_0_countries.geojson, raw/ne_10m_admin_1_states_provinces.geojson,
//         raw/ne_10m_populated_places.geojson
// Output: public/data/world.json            — world countries (TopoJSON)
//         public/data/index.json            — country catalogue (names, coverage counts)
//         public/data/country/<A3>.json     — regions (TopoJSON) + cities of one country
import fs from 'node:fs';
import path from 'node:path';
import { topology } from 'topojson-server';
import { presimplify, simplify, quantile, sphericalTriangleArea } from 'topojson-simplify';
import { feature } from 'topojson-client';
import { geoContains, geoArea, geoDistance } from 'd3-geo';

const RAW = 'raw';
const OUT = 'public/data';
const read = (f) => JSON.parse(fs.readFileSync(path.join(RAW, f), 'utf8'));
const write = (f, obj) => {
  const p = path.join(OUT, f);
  fs.mkdirSync(path.dirname(p), { recursive: true });
  fs.writeFileSync(p, JSON.stringify(obj));
  return fs.statSync(p).size;
};
const round = (n, d = 4) => Math.round(n * 10 ** d) / 10 ** d;
// Short Russian names where Natural Earth gives the long official form.
const RU_SHORT = { CHN: 'Китай', PRK: 'КНДР', KOR: 'Южная Корея', COD: 'ДР Конго', COG: 'Республика Конго', CAF: 'ЦАР', ARE: 'ОАЭ' };
const clean = (s) => (s && String(s).trim()) || null;

// d3-geo is spherical: an exterior ring must run clockwise, or the polygon
// means "everything except this shape". Normalise every polygon.
function rewind(geometry) {
  if (!geometry) return geometry;
  const fix = (rings) => (geoArea({ type: 'Polygon', coordinates: rings }) > 2 * Math.PI ? rings.map((r) => r.slice().reverse()) : rings);
  if (geometry.type === 'Polygon') geometry.coordinates = fix(geometry.coordinates);
  if (geometry.type === 'MultiPolygon') geometry.coordinates = geometry.coordinates.map(fix);
  return geometry;
}

/** Simplify to keep a share of points, or fewer when a vertex budget is given. */
function simplified(objects, quant, keep, name, budget) {
  // topojson-server mutates its input; work on a deep copy so the same features can be
  // simplified again at another level of detail.
  objects = structuredClone(name ? { [name]: objects } : objects);
  let topo = topology(objects, quant);
  topo = presimplify(topo, sphericalTriangleArea);
  if (budget) {
    let n = 0;
    for (const arc of topo.arcs) n += arc.length;
    keep = Math.min(keep, budget / n);
  }
  topo = simplify(topo, quantile(topo, keep)); // weights sorted descending: p = share of points kept
  // simplify() keeps each point's weight as a 3rd coordinate; rebuild a clean, quantized topology.
  const out = {};
  for (const [name, obj] of Object.entries(topo.objects)) {
    const fc = feature(topo, obj);
    for (const ft of fc.features) if (ft.geometry) ft.geometry = strip(ft.geometry);
    out[name] = fc;
  }
  return topology(out, quant);
}
// Vertex budgets per detail level.
const COUNTRY_BUDGET = 35000; // all regions of one country, drawn at country zoom
const REGION_BUDGET = 4000; // one selected region's outline, drawn at region zoom

function strip(g) {
  const two = (c) => (typeof c[0] === 'number' ? [c[0], c[1]] : c.map(two));
  return { ...g, coordinates: two(g.coordinates) };
}

// ---------- Countries ----------
const countriesRaw = read('ne_50m_admin_0_countries.geojson');
const countries = countriesRaw.features.map((f) => {
  const p = f.properties;
  return {
    type: 'Feature',
    id: p.ADM0_A3,
    properties: {
      name: p.NAME,
      name_ru: RU_SHORT[p.ADM0_A3] || clean(p.NAME_RU),
      iso2: p.ISO_A2_EH !== '-99' ? p.ISO_A2_EH : null,
      lx: round(p.LABEL_X, 3),
      ly: round(p.LABEL_Y, 3),
      ml: p.MIN_LABEL,
    },
    geometry: rewind(f.geometry),
  };
});
const countryMeta = new Map(
  countriesRaw.features.map((f) => [
    f.properties.ADM0_A3,
    {
      id: f.properties.ADM0_A3,
      name: f.properties.NAME,
      name_ru: RU_SHORT[f.properties.ADM0_A3] || clean(f.properties.NAME_RU),
      formal: clean(f.properties.FORMAL_EN),
      iso2: f.properties.ISO_A2_EH !== '-99' ? f.properties.ISO_A2_EH : null,
      iso3: f.properties.ISO_A3_EH !== '-99' ? f.properties.ISO_A3_EH : null,
      continent: f.properties.CONTINENT,
      subregion: f.properties.SUBREGION,
      sovereign: f.properties.SOVEREIGNT,
      type: f.properties.TYPE,
    },
  ])
);
// Level of detail: the planet view draws world-lo; world.json (detailed) is used once zoomed in.
const worldFC = { type: 'FeatureCollection', features: countries };
const worldSize = write('world.json', simplified(worldFC, 5e4, 0.3, 'countries'));
const worldLoSize = write('world-lo.json', simplified(worldFC, 2e4, 0.06, 'countries'));
console.log(`world.json  ${(worldSize / 1024).toFixed(0)} KB, world-lo.json ${(worldLoSize / 1024).toFixed(0)} KB, ${countries.length} countries`);

// ---------- Regions (admin-1) ----------
const admin1 = read('ne_10m_admin_1_states_provinces.geojson');
const regionsByCountry = new Map();
for (const f of admin1.features) {
  const p = f.properties;
  if (!f.geometry) continue;
  const feat = {
    type: 'Feature',
    id: p.adm1_code,
    properties: {
      name: clean(p.name_en) || clean(p.name) || p.adm1_code,
      name_ru: clean(p.name_ru),
      local: clean(p.name_local),
      type: clean(p.type_en) || clean(p.type),
      iso: clean(p.iso_3166_2),
      lat: round(p.latitude, 3),
      lon: round(p.longitude, 3),
      df: String(p.adm1_code).replace(/[^A-Za-z0-9_-]/g, (c) => '_' + c.charCodeAt(0).toString(16)), // detail file name
      _alt: [p.name, p.name_en, p.name_alt, p.gn_name, p.woe_name].filter(Boolean).map((s) => s.toLowerCase()),
    },
    geometry: rewind(f.geometry),
  };
  if (!regionsByCountry.has(p.adm0_a3)) regionsByCountry.set(p.adm0_a3, []);
  regionsByCountry.get(p.adm0_a3).push(feat);
}

// ---------- Cities ----------
const places = read('ne_10m_populated_places.geojson');
const citiesByCountry = new Map();
for (const f of places.features) {
  const p = f.properties;
  const c = {
    id: String(p.NE_ID),
    name: p.NAME,
    name_ru: clean(p.NAME_RU),
    lat: round(p.LATITUDE),
    lon: round(p.LONGITUDE),
    rank: p.SCALERANK,
    // Status flags come from Natural Earth's own classification, not from PIS.
    cap: p.ADM0CAP === 1 || /Admin-0 capital/.test(p.FEATURECLA) ? 2 : /Admin-1 capital/.test(p.FEATURECLA) ? 1 : 0,
    _adm1: (p.ADM1NAME || '').toLowerCase(),
  };
  if (!citiesByCountry.has(p.ADM0_A3)) citiesByCountry.set(p.ADM0_A3, []);
  citiesByCountry.get(p.ADM0_A3).push(c);
}

// ---------- Per-country files + index ----------
const index = [];
let totalRegions = 0, totalCities = 0, fallbackAssign = 0, regionBytes = 0;
for (const [id, meta] of countryMeta) {
  const regions = regionsByCountry.get(id) || [];
  const cities = (citiesByCountry.get(id) || []).sort((a, b) => a.rank - b.rank || b.cap - a.cap);

  // Assign each city to a region: point-in-polygon, then name match, then nearest label point.
  for (const c of cities) {
    const pt = [c.lon, c.lat];
    let r = regions.find((rf) => geoContains(rf, pt));
    if (!r && c._adm1) r = regions.find((rf) => rf.properties._alt.includes(c._adm1));
    if (!r && regions.length) {
      fallbackAssign++;
      r = regions.reduce((best, rf) => {
        const d = geoDistance(pt, [rf.properties.lon, rf.properties.lat]);
        return d < best.d ? { d, rf } : best;
      }, { d: Infinity }).rf;
    }
    c.region = r ? r.id : null;
    delete c._adm1;
  }
  for (const r of regions) {
    r.properties.area = round(geoArea(r) * 1e4, 3);
    r.properties.cities = cities.filter((c) => c.region === r.id).length;
    delete r.properties._alt;
  }

  // Most common unit type gives the country-specific name of its first admin level.
  const typeCount = {};
  for (const r of regions) if (r.properties.type) typeCount[r.properties.type] = (typeCount[r.properties.type] || 0) + 1;
  const unitType = Object.entries(typeCount).sort((a, b) => b[1] - a[1])[0]?.[0] || null;

  if (regions.length || cities.length) {
    // Country level: coarse enough to fit the vertex budget (Russia ~2%, small countries up to 15%).
    const topo = regions.length ? simplified({ type: 'FeatureCollection', features: regions }, 4e4, 0.3, 'regions', COUNTRY_BUDGET) : null;
    write(`country/${id}.json`, { id, regions: topo, cities });
    // Region level: a detailed outline per region, loaded only when that region is selected.
    for (const r of regions) {
      regionBytes += write(`region/${r.properties.df}.json`, simplified({ type: 'FeatureCollection', features: [r] }, 3e4, 0.6, 'region', REGION_BUDGET));
    }
  }
  totalRegions += regions.length;
  totalCities += cities.length;
  index.push({ ...meta, unitType, regions: regions.length, cities: cities.length });
}
index.sort((a, b) => a.name.localeCompare(b.name));
write('index.json', {
  source: 'Natural Earth (public domain): admin-0 1:50m, admin-1 1:10m, populated places 1:10m',
  countries: index,
  totals: { countries: index.length, regions: totalRegions, cities: totalCities },
});
const orphanRegions = [...regionsByCountry.keys()].filter((k) => !countryMeta.has(k));
console.log(`regions ${totalRegions}, cities ${totalCities}, nearest-fallback ${fallbackAssign}, region detail files ${(regionBytes / 1048576).toFixed(1)} MB`);
console.log(`countries without regions: ${index.filter((c) => !c.regions).map((c) => c.id).join(' ')}`);
console.log(`admin-1 codes with no country: ${orphanRegions.join(' ') || 'none'}`);
