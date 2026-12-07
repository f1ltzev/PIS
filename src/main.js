import { select } from 'd3-selection';
import { zoom, zoomIdentity } from 'd3-zoom';
import 'd3-transition';
import { geoNaturalEarth1, geoPath, geoGraticule10, geoArea } from 'd3-geo';
import { feature, mesh } from 'topojson-client';
import { t, nm, altName, getLang, setLang } from './i18n.js';
import './style.css';

const BASE = import.meta.env.BASE_URL;
const REF_W = 1000;
const MAX_ZOOM_FACTOR = 3000;
const FLY_MS = 900;
const LEVELS = ['planet', 'country', 'region', 'city'];

// ---------------------------------------------------------------- DOM
const $ = (s) => document.querySelector(s);
const app = $('#app');
const svg = select('#map');
const viewport = svg.select('#viewport');
const gCountries = svg.select('.layer-countries');
const gRegions = svg.select('.layer-regions');
const gCountryLabels = svg.select('.labels-countries');
const gRegionLabels = svg.select('.labels-regions');
const gCities = svg.select('.layer-cities');
const gMarks = svg.select('.layer-marks');
const tooltip = $('#tooltip');
const panelInner = $('#panel-inner');
const panel = $('#panel');
const searchInput = $('#search-input');
const searchResults = $('#search-results');

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const fmt = (n) => n.toLocaleString(getLang() === 'ru' ? 'ru-RU' : 'en-US');

// ---------------------------------------------------------------- Projection
const projection = geoNaturalEarth1();
projection.fitWidth(REF_W, { type: 'Sphere' });
const path = geoPath(projection);
const [[, ], [, REF_H]] = path.bounds({ type: 'Sphere' });
const SPHERE_BOUNDS = [[0, 0], [REF_W, REF_H]];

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

// ---------------------------------------------------------------- State
const state = {
  level: 'planet',
  country: null, // index entry
  data: null, // loaded country file (prepared)
  region: null, // prepared region feature
  city: null, // city object
  status: 'ready', // ready | loading | error
  error: null,
};
let index, countriesById, worldFeatures, worldById;
let cur = zoomIdentity;
let homeK = 1;
let navToken = 0;
const cache = new Map();
const isTouch = matchMedia('(pointer: coarse)').matches;

// ---------------------------------------------------------------- Zoom
const zoomer = zoom()
  .clickDistance(5)
  .on('zoom', (e) => {
    cur = e.transform;
    viewport.attr('transform', cur);
    scheduleOverlay();
  })
  .on('end', () => scheduleOverlay(true));
svg.call(zoomer).on('dblclick.zoom', null);

function fitArea() {
  const W = innerWidth, H = innerHeight;
  if (W > 820) {
    const pw = panel.offsetWidth || 360;
    return { x0: 32, y0: 150, x1: W - pw - 48, y1: H - 90 };
  }
  const ph = panel.classList.contains('collapsed') ? 64 : Math.min(panel.offsetHeight, H * 0.5);
  return { x0: 14, y0: 130, x1: W - 14, y1: H - ph - 12 };
}

function fitTransform([[bx0, by0], [bx1, by1]], pad = 0.88) {
  const a = fitArea();
  const bw = Math.max(bx1 - bx0, 0.02), bh = Math.max(by1 - by0, 0.02);
  let k = Math.min((a.x1 - a.x0) / bw, (a.y1 - a.y0) / bh) * pad;
  k = Math.max(homeK * 0.8, Math.min(homeK * MAX_ZOOM_FACTOR, k));
  const cx = (bx0 + bx1) / 2, cy = (by0 + by1) / 2;
  return zoomIdentity.translate((a.x0 + a.x1) / 2 - k * cx, (a.y0 + a.y1) / 2 - k * cy).scale(k);
}

function updateZoomExtent() {
  const a = fitArea();
  homeK = Math.min((a.x1 - a.x0) / REF_W, (a.y1 - a.y0) / REF_H) * 0.98;
  zoomer
    .scaleExtent([homeK * 0.8, homeK * MAX_ZOOM_FACTOR])
    .translateExtent([[-REF_W * 0.25, -REF_H * 0.25], [REF_W * 1.25, REF_H * 1.25]]);
}

const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches || new URLSearchParams(location.search).has('static');
function flyTo(transform, ms = FLY_MS) {
  if (ms === 0 || reducedMotion) svg.interrupt().call(zoomer.transform, transform);
  else svg.transition('fly').duration(ms).call(zoomer.transform, transform);
}

function targetTransform() {
  if (state.level === 'planet' || !state.country) return fitTransform(SPHERE_BOUNDS, 1);
  if (state.region) return fitTransform(state.region.focus);
  const wf = worldById.get(state.country.id);
  if (wf) return fitTransform(wf.focus);
  if (state.data?.bounds) return fitTransform(state.data.bounds);
  return fitTransform(SPHERE_BOUNDS, 1);
}

$('#zoom-in').onclick = () => svg.transition().duration(300).call(zoomer.scaleBy, 1.8);
$('#zoom-out').onclick = () => svg.transition().duration(300).call(zoomer.scaleBy, 1 / 1.8);
$('#zoom-home').onclick = () => flyTo(targetTransform(), 600);

// ---------------------------------------------------------------- Data
async function loadJSON(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${res.status} ${url}`);
  return res.json();
}

async function loadCountry(id) {
  if (cache.has(id)) return cache.get(id);
  const raw = await loadJSON(`${BASE}data/country/${id}.json`);
  const data = { id, regions: [], cities: raw.cities, outline: null, inner: null };
  if (raw.regions) {
    const obj = raw.regions.objects.regions;
    data.regions = feature(raw.regions, obj).features.map((f) => {
      sanitize(f);
      const b = path.bounds(f);
      const p = f.properties;
      return Object.assign(f, {
        d: path(f),
        focus: focusBounds(f),
        refW: b[1][0] - b[0][0],
        lp: projection([p.lon, p.lat]),
      });
    });
    data.inner = path(mesh(raw.regions, obj, (a, b) => a !== b));
    data.outline = path(mesh(raw.regions, obj, (a, b) => a === b));
    data.regionById = new Map(data.regions.map((r) => [r.id, r]));
  }
  for (const c of data.cities) c.p = projection([c.lon, c.lat]);
  cache.set(id, data);
  return data;
}

// ---------------------------------------------------------------- Routing
function parseHash() {
  const parts = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  return { c: parts[0] || null, r: parts[1] || null, ci: parts[2] || null };
}
function hashFor(c, r, ci) {
  return '#/' + [c, r, ci].filter((x) => x != null).map(encodeURIComponent).join('/');
}
function navigate(c, r, ci) {
  const h = hashFor(c, r, ci);
  if (location.hash === h) applyRoute();
  else location.hash = h;
}
const up = () => {
  if (state.level === 'city') navigate(state.country.id, state.region ? state.region.id : '~');
  else if (state.level === 'region') navigate(state.country.id);
  else if (state.level === 'country') navigate();
};

async function applyRoute() {
  const token = ++navToken;
  const route = parseHash();
  const prevLevel = state.level;
  hideTooltip();

  if (!route.c) {
    Object.assign(state, { level: 'planet', country: null, data: null, region: null, city: null, status: 'ready' });
    render();
    flyTo(targetTransform());
    return;
  }

  const country = countriesById.get(route.c);
  if (!country) {
    toast(t('notFound'));
    navigate();
    return;
  }
  const countryChanged = state.country?.id !== country.id;
  state.country = country;
  state.level = 'country';
  state.region = null;
  state.city = null;
  if (countryChanged) state.data = null;

  const hasFile = country.regions > 0 || country.cities > 0;
  if (hasFile && !cache.has(country.id)) {
    state.status = 'loading';
    render();
    flyTo(targetTransform());
    try {
      const data = await loadCountry(country.id);
      if (token !== navToken) return;
      state.data = data;
      state.status = 'ready';
    } catch (err) {
      if (token !== navToken) return;
      console.error(err);
      state.status = 'error';
      state.error = err;
      render();
      return;
    }
  } else {
    state.data = hasFile ? cache.get(country.id) : null;
    state.status = 'ready';
  }

  if (route.r && state.data) {
    const region = route.r === '~' ? null : state.data.regionById?.get(route.r);
    if (route.r !== '~' && !region) toast(t('notFound'));
    if (region) {
      state.region = region;
      state.level = 'region';
    }
    if (route.ci) {
      const city = state.data.cities.find((c) => c.id === route.ci);
      if (city && (!region || city.region === region.id)) {
        state.city = city;
        state.level = 'city';
      } else toast(t('notFound'));
    }
  }

  render();
  // City selection keeps the region framing; everything else flies to its target.
  const sameFrame = (state.level === 'city' && prevLevel === 'region') || (prevLevel === 'city' && state.level === 'region');
  if (!sameFrame || countryChanged) flyTo(targetTransform());
}
addEventListener('hashchange', applyRoute);

// ---------------------------------------------------------------- Static map layers
function drawWorld(topo) {
  const obj = topo.objects.countries;
  worldFeatures = feature(topo, obj).features.map((f) => {
    sanitize(f);
    const p = f.properties;
    return Object.assign(f, { d: path(f), focus: focusBounds(f), lp: projection([p.lx, p.ly]), area: path.area(f) });
  });
  worldById = new Map(worldFeatures.map((f) => [f.id, f]));

  svg.select('.sphere').attr('d', path({ type: 'Sphere' }));
  svg.select('.graticule').attr('d', path(geoGraticule10()));
  gCountries
    .selectAll('path')
    .data(worldFeatures, (d) => d.id)
    .join('path')
    .attr('class', 'country')
    .attr('d', (d) => d.d);
  const borders = path(mesh(topo, obj, (a, b) => a !== b));
  const coast = path(mesh(topo, obj, (a, b) => a === b));
  svg.select('.borders').attr('d', borders + coast);
  svg.select('.borders-glow').attr('d', borders + coast);
}

// Country hover + click (delegated)
gCountries
  .on('pointermove', (e) => {
    const d = e.target.__data__;
    if (!d) return;
    const entry = countriesById.get(d.id);
    setHover(e.target);
    showTooltip(e, nm(entry || d.properties), entry?.id === state.country?.id ? '' : t('level.country'));
  })
  .on('pointerleave', () => { setHover(null); hideTooltip(); })
  .on('click', (e) => {
    const d = e.target.__data__;
    if (!d || d.id === state.country?.id) return;
    navigate(d.id);
  });

gRegions
  .on('pointermove', (e) => {
    const d = e.target.__data__;
    if (!d) return;
    setHover(e.target);
    showTooltip(e, nm(d.properties), d.properties.type || t('level.region'));
  })
  .on('pointerleave', () => { setHover(null); hideTooltip(); })
  .on('click', (e) => {
    const d = e.target.__data__;
    if (!d) return;
    if (d === state.region && state.level === 'region') return;
    navigate(state.country.id, d.id);
  });

let hoverEl = null;
function setHover(el) {
  if (hoverEl === el) return;
  hoverEl?.classList.remove('hover');
  hoverEl = el;
  el?.classList.add('hover');
}

// ---------------------------------------------------------------- Dynamic rendering
function render() {
  app.dataset.level = state.level;
  app.dataset.status = state.status;
  document.querySelector('.progress').classList.toggle('active', state.status === 'loading');

  // Countries: mark the selected one
  gCountries.selectAll('path').classed('selected', (d) => d.id === state.country?.id);

  // Regions
  const regions = state.level !== 'planet' && state.data ? state.data.regions : [];
  gRegions
    .selectAll('path')
    .data(regions, (d) => d.id)
    .join(
      (enter) => enter.append('path').attr('class', 'region entering').attr('d', (d) => d.d)
        .call((s) => setTimeout(() => s.classed('entering', false), 20)),
    )
    .classed('selected', (d) => d === state.region)
    .classed('dim', (d) => !!state.region && d !== state.region);
  const showLines = regions.length > 0;
  svg.select('.region-borders').attr('d', showLines ? state.data.inner : null);
  svg.select('.country-outline').attr('d', showLines ? state.data.outline : null);
  svg.select('.country-outline-glow').attr('d', showLines ? state.data.outline : null);
  svg.select('.region-selected').attr('d', state.region ? state.region.d : null);
  app.classList.toggle('has-regions', showLines);

  renderCities();
  renderMarks();
  buildLabels();
  scheduleOverlay(true);
  renderChrome();
  renderPanel();
}

function visibleCities() {
  if (!state.data) return [];
  if (state.region) return state.data.cities.filter((c) => c.region === state.region.id);
  if (state.level === 'country' && !state.data.regions.length) return state.data.cities;
  return [];
}

function renderCities() {
  const cities = visibleCities();
  const g = gCities
    .selectAll('g.city')
    .data(cities, (d) => d.id)
    .join((enter) => {
      const e = enter.append('g').attr('class', 'city');
      e.append('circle').attr('class', 'hit').attr('r', isTouch ? 14 : 9);
      e.append('circle').attr('class', 'dot');
      e.append('text').attr('class', 'city-label').attr('x', 8).attr('dy', '0.35em');
      return e;
    })
    .classed('cap', (d) => d.cap === 2)
    .classed('cap1', (d) => d.cap === 1)
    .classed('selected', (d) => d === state.city);
  g.select('.dot').attr('r', (d) => (d.cap === 2 ? 4 : d.cap === 1 ? 3.2 : 2.5));
  g.select('text').text((d) => nm(d));
  g.on('pointerenter', (e, d) => showTooltip(e, nm(d), d.cap === 2 ? t('cap2') : t('level.city')))
    .on('pointermove', (e, d) => showTooltip(e, nm(d), d.cap === 2 ? t('cap2') : t('level.city')))
    .on('pointerleave', hideTooltip)
    .on('click', (e, d) => {
      e.stopPropagation();
      navigate(state.country.id, d.region || '~', d.id);
    });
}

function renderMarks() {
  const marks = state.city ? [state.city] : [];
  gMarks
    .selectAll('g.ring')
    .data(marks, (d) => d.id)
    .join((enter) => {
      const e = enter.append('g').attr('class', 'ring');
      e.append('circle').attr('class', 'r1').attr('r', 11);
      e.append('circle').attr('class', 'r2').attr('r', 20);
      e.append('circle').attr('class', 'r3').attr('r', 20);
      e.append('path').attr('class', 'ticks').attr('d', 'M0,-26v6M0,26v-6M-26,0h6M26,0h-6');
      return e;
    });
}

// ---------------------------------------------------------------- Labels (screen space)
let countryLabelData = [];
let regionLabelData = [];

function buildLabels() {
  const sel = state.country?.id;
  countryLabelData = worldFeatures
    .filter((f) => f.lp && f.id !== sel && !(state.level !== 'planet' && !f.lp))
    .map((f) => ({ id: f.id, text: nm(countriesById.get(f.id) || f.properties), p: f.lp, ml: f.properties.ml ?? 6, area: f.area }))
    .sort((a, b) => a.ml - b.ml || b.area - a.area);
  if (state.level !== 'planet' && state.country && !state.data?.regions?.length) {
    // No regions: label the selected country itself.
    const wf = worldById.get(sel);
    if (wf?.lp) countryLabelData.unshift({ id: sel, text: nm(state.country), p: wf.lp, ml: 0, area: Infinity, self: true });
  }
  gCountryLabels
    .selectAll('text')
    .data(countryLabelData, (d) => d.id)
    .join('text')
    .attr('class', (d) => `clabel ml${Math.min(6, Math.max(2, Math.floor(d.ml)))}${d.self ? ' self' : ''}`)
    .text((d) => d.text);

  regionLabelData = state.level !== 'planet' && state.data
    ? state.data.regions
        .map((r) => ({ id: r.id, text: nm(r.properties), p: r.lp, refW: r.refW, area: r.properties.area, sel: r === state.region }))
        .sort((a, b) => b.sel - a.sel || b.area - a.area)
    : [];
  gRegionLabels
    .selectAll('text')
    .data(regionLabelData, (d) => d.id)
    .join('text')
    .attr('class', 'rlabel')
    .classed('sel', (d) => d.sel)
    .text((d) => d.text);
}

let overlayRaf = 0, lastCollide = 0;
function scheduleOverlay(force) {
  if (force) {
    // Final positions (zoom end, re-render) are applied right away, not on the next frame.
    cancelAnimationFrame(overlayRaf);
    overlayRaf = 0;
    lastCollide = performance.now();
    updateOverlay(true);
    return;
  }
  if (overlayRaf) return;
  overlayRaf = requestAnimationFrame(() => {
    overlayRaf = 0;
    const now = performance.now();
    const collide = now - lastCollide > 140;
    if (collide) lastCollide = now;
    updateOverlay(collide);
  });
}

const charW = (size) => size * 0.56;
function updateOverlay(collide) {
  const k = cur.k;
  const W = innerWidth, H = innerHeight;
  const zl = Math.log2(k / homeK);
  const pos = (d) => [cur.applyX(d.p[0]), cur.applyY(d.p[1])];

  gCountryLabels.selectAll('text').attr('transform', (d) => { const [x, y] = pos(d); return `translate(${x},${y})`; });
  gRegionLabels.selectAll('text').attr('transform', (d) => { const [x, y] = pos(d); return `translate(${x},${y})`; });
  gCities.selectAll('g.city').attr('transform', (d) => `translate(${cur.applyX(d.p[0])},${cur.applyY(d.p[1])})`);
  gMarks.selectAll('g.ring').attr('transform', (d) => `translate(${cur.applyX(d.p[0])},${cur.applyY(d.p[1])})`);

  if (!collide) return;
  const boxes = [];
  const fits = (x, y, w, h) => {
    if (x + w < 0 || x - w > W || y < -h || y > H + h) return false;
    const b = [x - w / 2 - 3, y - h / 2 - 2, x + w / 2 + 3, y + h / 2 + 2];
    for (const o of boxes) if (b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]) return false;
    boxes.push(b);
    return true;
  };

  // City labels and markers take priority in region view.
  const cityLabels = gCities.selectAll('g.city');
  cityLabels.each(function (d) {
    const [x, y] = [cur.applyX(d.p[0]), cur.applyY(d.p[1])];
    boxes.push([x - 4, y - 4, x + 4, y + 4]);
  });
  const citySorted = cityLabels.nodes().map((n) => n.__data__).sort((a, b) => (b === state.city) - (a === state.city) || b.cap - a.cap || a.rank - b.rank);
  const cityShow = new Set();
  for (const d of citySorted) {
    const x = cur.applyX(d.p[0]), y = cur.applyY(d.p[1]);
    const w = nm(d).length * charW(12) + 4;
    // Label sits to the right of the dot.
    if (fits(x + 8 + w / 2, y, w, 14) || d === state.city) cityShow.add(d);
  }
  cityLabels.select('text').classed('hidden', (d) => !cityShow.has(d));

  // Region labels
  const regionShow = new Set();
  for (const d of regionLabelData) {
    const [x, y] = pos(d);
    const size = d.sel ? 13 : 11;
    const w = d.text.length * charW(size) * 1.1;
    const big = d.refW * k > w * 0.7;
    if ((big || d.sel) && fits(x, y, w, size + 2)) regionShow.add(d.id);
  }
  gRegionLabels.selectAll('text').classed('hidden', (d) => !regionShow.has(d.id));

  // Country labels: Natural Earth MIN_LABEL rank gates by zoom, then collision.
  const threshold = 3.4 + zl * 1.5;
  const countryShow = new Set();
  for (const d of countryLabelData) {
    if (!d.self && d.ml > threshold) continue;
    // Skip specks (small islands) until they are big enough on screen to read as land.
    if (!d.self && d.area * k * k < 60) continue;
    const [x, y] = pos(d);
    const size = d.ml < 3 ? 12 : d.ml < 4 ? 11 : 10;
    const w = d.text.length * charW(size) * 1.15;
    if (fits(x, y, w, size + 2)) countryShow.add(d.id);
  }
  gCountryLabels.selectAll('text').classed('hidden', (d) => !countryShow.has(d.id));
}

// ---------------------------------------------------------------- Tooltip / toast
function showTooltip(e, title, sub) {
  if (isTouch) return;
  tooltip.hidden = false;
  tooltip.innerHTML = `<b>${esc(title)}</b>${sub ? `<span>${esc(sub)}</span>` : ''}`;
  const x = Math.min(e.clientX + 14, innerWidth - tooltip.offsetWidth - 8);
  const y = Math.min(e.clientY + 16, innerHeight - tooltip.offsetHeight - 8);
  tooltip.style.transform = `translate(${x}px,${y}px)`;
}
function hideTooltip() { tooltip.hidden = true; }

let toastTimer;
function toast(msg) {
  const el = $('#toast');
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), 3200);
}

// ---------------------------------------------------------------- Chrome: header, crumbs, levels
function renderChrome() {
  $('#mode-title').textContent = t('mode')[state.level];
  const crumbs = [{ label: t('planet'), href: '#/' }];
  if (state.country) crumbs.push({ label: nm(state.country), href: hashFor(state.country.id) });
  if (state.region) crumbs.push({ label: nm(state.region.properties), href: hashFor(state.country.id, state.region.id) });
  if (state.city) crumbs.push({ label: nm(state.city), href: null });
  $('#crumbs').innerHTML = crumbs
    .map((c, i) => {
      const last = i === crumbs.length - 1;
      return `${i ? '<span class="sep" aria-hidden="true">/</span>' : ''}${last
        ? `<span class="crumb current" aria-current="page">${esc(c.label)}</span>`
        : `<a class="crumb" href="${c.href}">${esc(c.label)}</a>`}`;
    })
    .join('');

  const li = LEVELS.indexOf(state.level);
  $('#levels').innerHTML = LEVELS.map(
    (l, i) => `<span class="lvl${i === li ? ' on' : ''}${i < li ? ' past' : ''}"><i></i>${esc(t('level')[l])}</span>`
  ).join('');
  $('#hints').innerHTML = (isTouch ? t('hintsTouch') : t('hints')).map((h) => `<span>${esc(h)}</span>`).join('');

  $('#legend').innerHTML = `
    <div class="legend-title">${esc(t('legendTitle'))}</div>
    <div class="lg"><i class="sw sw-border"></i>${esc(t('legend.border'))}</div>
    <div class="lg"><i class="sw sw-admin"></i>${esc(t('legend.admin'))}</div>
    <div class="lg"><i class="sw sw-city"></i>${esc(t('legend.city'))}</div>
    <div class="lg"><i class="sw sw-cap"></i>${esc(t('legend.capital'))}</div>
    <div class="lg"><i class="sw sw-sel"></i>${esc(t('legend.selection'))}</div>
    <div class="legend-note">${esc(t('legendNote'))}</div>`;
  $('#demo-badge').textContent = t('demo');
  searchInput.placeholder = t('searchPh');
  $('#lang').textContent = getLang() === 'ru' ? 'EN' : 'RU';
  $('#lang').title = getLang() === 'ru' ? 'Switch to English' : 'Переключить на русский';
}

// ---------------------------------------------------------------- Panel
const kv = (rows) =>
  `<dl class="kv">${rows.filter((r) => r[1] != null && r[1] !== '').map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join('')}</dl>`;
const note = (text, kind = 'info') => `<div class="note note-${kind}"><i></i><p>${esc(text)}</p></div>`;
const provenance = () => `<p class="prov">${esc(t('provenance'))}</p>`;
const reserved = () => `<section class="reserved"><h3>${esc(t('reserved'))}</h3><p>${esc(t('reservedText'))}</p></section>`;

function head(levelKey, title, sub, back) {
  return `
    <div class="p-head">
      <div class="p-tag"><span>${esc(t('level')[levelKey])}</span>${back ? `<button class="p-back" data-up type="button">← ${esc(t('back'))}</button>` : ''}</div>
      <h1>${esc(title)}</h1>
      ${sub ? `<p class="p-sub">${esc(sub)}</p>` : ''}
    </div>`;
}

function listBlock(title, items, kind) {
  const filter = items.length > 10 ? `<input class="p-filter" type="search" placeholder="${esc(t('filter'))}" data-filter="${kind}" />` : '';
  return `
    <section class="p-list">
      <h3>${esc(title)} <span class="count">${fmt(items.length)}</span></h3>
      ${filter}
      <ul data-list="${kind}">${items.map((it) => `
        <li data-search="${esc(it.search)}"><a href="${it.href}">${it.badge || ''}<span class="li-name">${esc(it.label)}</span>${it.meta ? `<span class="li-meta">${esc(it.meta)}</span>` : ''}</a></li>`).join('')}
      </ul>
      <p class="p-empty" hidden>${esc(t('noMatches'))}</p>
    </section>`;
}

function renderPanel() {
  let html = '';
  const s = state;
  if (s.level === 'planet') {
    const tot = index.totals;
    html = `
      ${head('planet', t('earth'), 'GLOBAL OVERVIEW')}
      <p class="p-lead">${esc(t('intro'))}</p>
      <section class="stats">
        <h3>${esc(t('coverage'))}</h3>
        <div class="stat-row">
          <div class="stat"><b>${fmt(tot.countries)}</b><span>${esc(t('countries'))}</span></div>
          <div class="stat"><b>${fmt(tot.regions)}</b><span>${esc(t('regions'))}</span></div>
          <div class="stat"><b>${fmt(tot.cities)}</b><span>${esc(t('cities'))}</span></div>
        </div>
      </section>
      <section class="howto"><h3>${esc(t('howto'))}</h3><ol>${t('howtoSteps').map((x) => `<li>${esc(x)}</li>`).join('')}</ol></section>
      ${provenance()}`;
  } else if (s.status === 'loading') {
    html = `${head('country', nm(s.country), altName(s.country), true)}
      <div class="loading"><span class="scan"></span>${esc(t('loading'))}</div>
      <div class="skeleton"><i></i><i></i><i></i><i></i></div>`;
  } else if (s.status === 'error') {
    html = `${head('country', nm(s.country), altName(s.country), true)}
      ${note(t('errorTitle') + '. ' + t('errorText'), 'error')}
      <button class="btn" data-retry type="button">${esc(t('retry'))}</button>`;
  } else if (s.level === 'country') {
    const c = s.country;
    const regions = s.data?.regions || [];
    const types = {};
    for (const r of regions) if (r.properties.type) types[r.properties.type] = (types[r.properties.type] || 0) + 1;
    const typeList = Object.entries(types).sort((a, b) => b[1] - a[1]);
    const typeStr = typeList.slice(0, 4).map(([k, v]) => `${esc(k)} <span class="dim">${v}</span>`).join(', ') + (typeList.length > 4 ? ' …' : '');
    html = `
      ${head('country', nm(c), altName(c) || (c.formal !== c.name ? c.formal : ''), true)}
      ${kv([
        [t('iso'), [c.iso2, c.iso3].filter(Boolean).map(esc).join(' · ')],
        [t('continent'), esc(c.continent)],
        [t('subregion'), esc(c.subregion)],
        [t('sovereign'), c.sovereign && c.sovereign !== c.name ? esc(c.sovereign) : null],
        [typeList.length > 1 ? t('unitTypes') : t('unitType'), typeList.length ? typeStr : null],
      ])}`;
    if (regions.length) {
      html += listBlock(
        t('regionsOf'),
        [...regions].sort((a, b) => nm(a.properties).localeCompare(nm(b.properties))).map((r) => ({
          label: nm(r.properties),
          meta: r.properties.type || '',
          href: hashFor(c.id, r.id),
          search: [r.properties.name, r.properties.name_ru, r.properties.local].filter(Boolean).join(' ').toLowerCase(),
        })),
        'regions'
      );
    } else {
      html += note(t('unavailRegions'), 'warn');
      const cities = s.data?.cities || [];
      if (cities.length) html += cityList(cities, c.id);
    }
    html += reserved() + provenance();
  } else if (s.level === 'region') {
    const r = s.region;
    const cities = visibleCities();
    html = `
      ${head('region', nm(r.properties), altName(r.properties) || (r.properties.local !== r.properties.name ? r.properties.local : ''), true)}
      ${kv([
        [t('country'), `<a href="${hashFor(s.country.id)}">${esc(nm(s.country))}</a>`],
        [t('type'), esc(r.properties.type)],
        [t('iso'), esc(r.properties.iso)],
      ])}`;
    html += cities.length ? cityList(cities, s.country.id) + `<p class="p-cov">${esc(t('coverageNote')(cities.length))}</p>` : note(t('unavailCities'), 'warn');
    html += reserved() + provenance();
  } else if (s.level === 'city') {
    const c = s.city;
    const lat = `${Math.abs(c.lat).toFixed(4)}° ${c.lat >= 0 ? 'N' : 'S'}`;
    const lon = `${Math.abs(c.lon).toFixed(4)}° ${c.lon >= 0 ? 'E' : 'W'}`;
    html = `
      ${head('city', nm(c), altName(c), true)}
      ${kv([
        [t('country'), `<a href="${hashFor(s.country.id)}">${esc(nm(s.country))}</a>`],
        [t('region'), s.region ? `<a href="${hashFor(s.country.id, s.region.id)}">${esc(nm(s.region.properties))}</a>` : null],
        [t('coords'), `<span class="mono">${lat}, ${lon}</span>`],
        [t('status'), c.cap ? esc(c.cap === 2 ? t('cap2') : t('cap1')) : null],
      ])}
      ${note(t('cityPlaceholder'), 'info')}
      ${reserved()}
      ${provenance()}`;
  }
  panelInner.innerHTML = html;
  panelInner.scrollTop = 0;
}

function cityList(cities, cid) {
  return listBlock(
    t('citiesOf'),
    [...cities].sort((a, b) => b.cap - a.cap || a.rank - b.rank || nm(a).localeCompare(nm(b))).map((ci) => ({
      label: nm(ci),
      badge: `<i class="li-dot${ci.cap === 2 ? ' cap' : ci.cap === 1 ? ' cap1' : ''}"></i>`,
      meta: ci.cap === 2 ? t('cap2') : ci.cap === 1 ? t('cap1') : '',
      href: hashFor(cid, ci.region || '~', ci.id),
      search: [ci.name, ci.name_ru].filter(Boolean).join(' ').toLowerCase(),
    })),
    'cities'
  );
}

panelInner.addEventListener('click', (e) => {
  if (e.target.closest('[data-up]')) up();
  if (e.target.closest('[data-retry]')) { cache.delete(state.country.id); applyRoute(); }
});
panelInner.addEventListener('input', (e) => {
  const input = e.target.closest('[data-filter]');
  if (!input) return;
  const q = input.value.trim().toLowerCase();
  const list = input.parentElement.querySelector('ul');
  let shown = 0;
  for (const li of list.children) {
    const ok = !q || li.dataset.search.includes(q);
    li.hidden = !ok;
    shown += ok;
  }
  input.parentElement.querySelector('.p-empty').hidden = shown > 0;
});
// Hovering a list item highlights the object on the map.
panelInner.addEventListener('pointerover', (e) => {
  const a = e.target.closest('.p-list a');
  if (!a) return;
  const parts = a.getAttribute('href').replace(/^#\//, '').split('/').map(decodeURIComponent);
  if (parts.length === 2) setHover(gRegions.selectAll('path').filter((d) => d.id === parts[1]).node());
  if (parts.length === 3) {
    gCities.selectAll('g.city').classed('hover', (d) => d.id === parts[2]);
  }
});
panelInner.addEventListener('pointerout', (e) => {
  if (!e.target.closest('.p-list a')) return;
  setHover(null);
  gCities.selectAll('g.city').classed('hover', false);
});

$('#panel-grip').onclick = () => {
  panel.classList.toggle('collapsed');
  setTimeout(() => { updateZoomExtent(); flyTo(targetTransform(), 400); }, 260);
};

// ---------------------------------------------------------------- Search
let results = [], activeIdx = -1;
function norm(s) { return (s || '').toLowerCase().replace(/ё/g, 'е'); }

function runSearch() {
  const q = norm(searchInput.value.trim());
  if (!q) { closeSearch(); return; }
  const score = (names) => {
    let best = 0;
    for (const n of names) {
      const s = norm(n);
      if (!s) continue;
      if (s === q) best = Math.max(best, 4);
      else if (s.startsWith(q)) best = Math.max(best, 3);
      else if (s.split(/[\s\-(]/).some((w) => w.startsWith(q))) best = Math.max(best, 2);
      else if (q.length > 2 && s.includes(q)) best = Math.max(best, 1);
    }
    return best;
  };
  const countryHits = index.countries
    .map((c) => ({ c, s: score([c.name, c.name_ru, c.formal]) + (q.length <= 3 && [c.iso2, c.iso3].some((x) => norm(x) === q) ? 3.5 : 0) }))
    .filter((x) => x.s > 0)
    .sort((a, b) => b.s - a.s || nm(a.c).localeCompare(nm(b.c)))
    .slice(0, 7)
    .map(({ c }) => ({ kind: 'country', label: nm(c), meta: [c.iso2, c.continent].filter(Boolean).join(' · '), go: () => navigate(c.id) }));

  const local = [];
  if (state.data && q.length >= 2) {
    for (const r of state.data.regions) {
      if (score([r.properties.name, r.properties.name_ru, r.properties.local]) > 1)
        local.push({ kind: 'region', label: nm(r.properties), meta: r.properties.type || t('level.region'), go: () => navigate(state.country.id, r.id) });
    }
    for (const c of state.data.cities) {
      if (score([c.name, c.name_ru]) > 1)
        local.push({ kind: 'city', label: nm(c), meta: t('level.city'), go: () => navigate(state.country.id, c.region || '~', c.id) });
    }
  }
  results = [...countryHits, ...local.slice(0, 6)];
  activeIdx = results.length ? 0 : -1;

  let html = '';
  if (countryHits.length) html += `<li class="sr-group" role="presentation">${esc(t('searchCountries'))}</li>`;
  results.forEach((r, i) => {
    if (i === countryHits.length && local.length) html += `<li class="sr-group" role="presentation">${esc(t('searchHere'))} · ${esc(nm(state.country))}</li>`;
    html += `<li role="option" id="sr-${i}" data-i="${i}" class="sr sr-${r.kind}${i === activeIdx ? ' active' : ''}" aria-selected="${i === activeIdx}"><span>${esc(r.label)}</span><small>${esc(r.meta)}</small></li>`;
  });
  if (!results.length) html = `<li class="sr-empty" role="presentation"><b>${esc(t('noResults'))}</b><span>${esc(t('noResultsHint'))}</span></li>`;
  searchResults.innerHTML = html;
  searchResults.hidden = false;
  searchInput.setAttribute('aria-expanded', 'true');
  searchInput.setAttribute('aria-activedescendant', activeIdx >= 0 ? `sr-${activeIdx}` : '');
}
function closeSearch() {
  searchResults.hidden = true;
  searchInput.setAttribute('aria-expanded', 'false');
  results = [];
}
function pick(i) {
  const r = results[i];
  if (!r) return;
  searchInput.value = '';
  closeSearch();
  searchInput.blur();
  r.go();
}
searchInput.addEventListener('input', runSearch);
searchInput.addEventListener('focus', () => searchInput.value && runSearch());
searchInput.addEventListener('keydown', (e) => {
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    if (!results.length) return;
    activeIdx = (activeIdx + (e.key === 'ArrowDown' ? 1 : -1) + results.length) % results.length;
    searchResults.querySelectorAll('.sr').forEach((li) => {
      const on = +li.dataset.i === activeIdx;
      li.classList.toggle('active', on);
      li.setAttribute('aria-selected', on);
      if (on) li.scrollIntoView({ block: 'nearest' });
    });
    searchInput.setAttribute('aria-activedescendant', `sr-${activeIdx}`);
  } else if (e.key === 'Enter') {
    e.preventDefault();
    pick(activeIdx);
  } else if (e.key === 'Escape') {
    e.stopPropagation();
    if (searchInput.value) { searchInput.value = ''; closeSearch(); } else searchInput.blur();
  }
});
searchResults.addEventListener('pointerdown', (e) => {
  const li = e.target.closest('.sr');
  if (li) { e.preventDefault(); pick(+li.dataset.i); }
});
searchInput.addEventListener('blur', () => setTimeout(closeSearch, 120));

// ---------------------------------------------------------------- Keyboard & misc
addEventListener('keydown', (e) => {
  const typing = /INPUT|TEXTAREA/.test(document.activeElement?.tagName);
  if (e.key === '/' && !typing) { e.preventDefault(); searchInput.focus(); }
  else if (e.key === 'Escape' && !typing) up();
  else if ((e.key === '+' || e.key === '=') && !typing) $('#zoom-in').click();
  else if (e.key === '-' && !typing) $('#zoom-out').click();
});

$('#lang').onclick = () => {
  setLang(getLang() === 'ru' ? 'en' : 'ru');
  render();
};

let resizeTimer;
addEventListener('resize', () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    updateZoomExtent();
    flyTo(targetTransform(), 0);
    scheduleOverlay(true);
  }, 120);
});

// ---------------------------------------------------------------- Boot
async function boot() {
  app.dataset.status = 'loading';
  document.querySelector('.progress').classList.add('active');
  try {
    const [idx, world] = await Promise.all([loadJSON(`${BASE}data/index.json`), loadJSON(`${BASE}data/world.json`)]);
    index = idx;
    countriesById = new Map(index.countries.map((c) => [c.id, c]));
    drawWorld(world);
  } catch (err) {
    console.error(err);
    app.dataset.status = 'error';
    panelInner.innerHTML = `${note(t('errorTitle') + '. ' + t('errorText'), 'error')}<button class="btn" type="button" onclick="location.reload()">${esc(t('retry'))}</button>`;
    return;
  }
  updateZoomExtent();
  svg.call(zoomer.transform, fitTransform(SPHERE_BOUNDS, 1));
  app.classList.add('ready');
  await applyRoute();
}
boot();
