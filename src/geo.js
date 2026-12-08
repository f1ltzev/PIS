// Shared projection and geometry processing. Used by the geometry worker (all heavy work)
// and by the main thread (projection constants only).
import { geoNaturalEarth1, geoPath, geoGraticule10, geoArea } from 'd3-geo';
import { feature, mesh, merge } from 'topojson-client';

export const REF_W = 1000;
export const projection = geoNaturalEarth1();
projection.fitWidth(REF_W, { type: 'Sphere' });
export const path = geoPath(projection);
export const REF_H = path.bounds({ type: 'Sphere' })[1][1];
export const SPHERE_BOUNDS = [[0, 0], [REF_W, REF_H]];

/** Reverse polygons whose ring order means "the whole sphere minus this shape". */
function sanitize(f) {
  const g = f.geometry;
  if (!g) return f;
  const fix = (rings) => (geoArea({ type: 'Polygon', coordinates: rings }) > 2 * Math.PI ? rings.map((r) => r.slice().reverse()) : rings);
  if (g.type === 'Polygon') g.coordinates = fix(g.coordinates);
  else if (g.type === 'MultiPolygon') g.coordinates = g.coordinates.map(fix);
  return f;
}

/**
 * Bounds for zooming. Starts from the largest polygon and adds only parts that are
 * reasonably close, so far-flung islands or pieces split by the antimeridian
 * (Chukotka, overseas territories) don't zoom the map out to the whole world.
 */
function focusBounds(f) {
  const g = f.geometry;
  if (!g) return null;
  const polys = g.type === 'MultiPolygon' ? g.coordinates.map((c) => ({ type: 'Polygon', coordinates: c })) : [g];
  const items = polys
    .map((p) => ({ b: path.bounds(p), a: path.area(p) }))
    .filter((i) => Number.isFinite(i.b[0][0]))
    .sort((a, b) => b.a - a.a);
  if (!items.length) return path.bounds(f);
  let [[x0, y0], [x1, y1]] = items[0].b;
  for (const { b } of items.slice(1)) {
    const size = Math.max(x1 - x0, y1 - y0, 3);
    const dx = Math.max(0, b[0][0] - x1, x0 - b[1][0]);
    const dy = Math.max(0, b[0][1] - y1, y0 - b[1][1]);
    if (Math.hypot(dx, dy) < size * 0.6) {
      x0 = Math.min(x0, b[0][0]); y0 = Math.min(y0, b[0][1]);
      x1 = Math.max(x1, b[1][0]); y1 = Math.max(y1, b[1][1]);
    }
  }
  return [[x0, y0], [x1, y1]];
}

/**
 * Projected outline of a shape, exactly as drawn (after clipping), as flat Float32 x/y pairs
 * plus ring start indices. Used for hit-testing on the main thread instead of DOM paths.
 */
function hitShape(f) {
  const xy = [], starts = [];
  geoPath(projection, {
    moveTo(x, y) { starts.push(xy.length >> 1); xy.push(x, y); },
    lineTo(x, y) { xy.push(x, y); },
    closePath() {},
    arc() {},
  })(f);
  const b = path.bounds(f);
  return { xy: Float32Array.from(xy), starts: Uint32Array.from(starts), bbox: [b[0][0], b[0][1], b[1][0], b[1][1]] };
}

/** World topology → path strings and per-country metadata. No geometry leaves the worker. */
export function processWorld(topo) {
  const obj = topo.objects.countries;
  const countries = feature(topo, obj).features.map((f) => {
    sanitize(f);
    const p = f.properties;
    return { id: f.id, properties: p, d: path(f), focus: focusBounds(f), lp: projection([p.lx, p.ly]), area: path.area(f), hit: hitShape(f) };
  });
  return {
    countries,
    land: path(merge(topo, obj.geometries)),
    borders: path(mesh(topo, obj, (a, b) => a !== b)) + path(mesh(topo, obj, (a, b) => a === b)),
    sphere: path({ type: 'Sphere' }),
    graticule: path(geoGraticule10()),
  };
}

/** Country file → region paths, merged fill, border meshes, projected cities. */
export function processCountry(raw) {
  const out = { id: raw.id, regions: [], cities: raw.cities, inner: null, outline: null, fill: null };
  if (raw.regions) {
    const obj = raw.regions.objects.regions;
    out.regions = feature(raw.regions, obj).features.map((f) => {
      sanitize(f);
      const b = path.bounds(f);
      const p = f.properties;
      return { id: f.id, properties: p, d: path(f), focus: focusBounds(f), refW: b[1][0] - b[0][0], lp: projection([p.lon, p.lat]), hit: hitShape(f) };
    });
    out.inner = path(mesh(raw.regions, obj, (a, b) => a !== b));
    out.outline = path(mesh(raw.regions, obj, (a, b) => a === b));
    out.fill = path(merge(raw.regions, obj.geometries));
  }
  for (const c of out.cities) c.p = projection([c.lon, c.lat]);
  return out;
}

/** One region's detailed outline (region level of detail). */
export function processRegion(topo) {
  const f = sanitize(feature(topo, topo.objects.region).features[0]);
  return { d: path(f) };
}

/** Typed-array buffers in a result, so postMessage can transfer them instead of copying. */
export function transferables(result) {
  const out = [];
  for (const list of [result.countries, result.regions]) if (list) for (const it of list) if (it.hit) out.push(it.hit.xy.buffer, it.hit.starts.buffer);
  return out;
}
