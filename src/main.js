import { select } from 'd3-selection';
import { zoom, zoomIdentity } from 'd3-zoom';
import 'd3-transition';
import { REF_W, REF_H, SPHERE_BOUNDS } from './geo.js';
import { t, nm, altName, getLang, setLang } from './i18n.js';
import { createNewsController } from './news/controller.js';
import { newsCount, newsSectionHtml, renderNewsLayer } from './news/render.js';
import { newsState } from './news/state.js';
import { createEventsController } from './events/controller.js';
import { eventAt, eventCount, eventsSectionHtml, renderEventsLayer } from './events/render.js';
import { evState, setTab } from './events/state.js';
import { createHazardsController, hazardAt, hazardsSectionHtml, hazardTip, hzState, renderHazardsLayer } from './hazards/layer.js';
import { clearResearch, researchActive, researchFormHtml, researchResultsHtml, runResearch, runSynthesis } from './research/panel.js';
import './style.css';

const BASE = import.meta.env.BASE_URL;
const MAX_ZOOM_FACTOR = 3000;
const FLY_MS = 900;
const LEVELS = ['planet', 'country', 'region', 'city'];

// ---------------------------------------------------------------- DOM
const $ = (s) => document.querySelector(s);
const app = $('#app');
const mapEl = select('#map'); // zoom target: a plain div wrapping the three SVG layers
const viewports = mapEl.selectAll('.viewport');
const base = select('#map-base');
const hl = select('#map-hl');
const gCountryLabels = select('.labels-countries');
const gRegionLabels = select('.labels-regions');
const gCities = select('.layer-cities');
const gMarks = select('.layer-marks');
const gData = hl.select('.layer-data'); // backend data (map space; marker size kept constant via --k)
const gHazards = gData.append('g').attr('class', 'hazards-g'); // natural hazards (official feeds), lowest
const gNews = gData.append('g').attr('class', 'news-g'); // news mentions: circles
const gEvents = gData.append('g').attr('class', 'events-g'); // events: diamonds, above the news
const hoverShape = hl.select('.hover-shape').node();
const tooltip = $('#tooltip');
const panelInner = $('#panel-inner');
const panel = $('#panel');
const searchInput = $('#search-input');
const searchResults = $('#search-results');

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const fmt = (n) => n.toLocaleString(getLang() === 'ru' ? 'ru-RU' : 'en-US');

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
// Prepared country data, most recently used last. Bounded so long sessions don't grow memory.
const cache = new Map();
const CACHE_MAX = 6;
function cacheGet(id) {
  const v = cache.get(id);
  if (v) { cache.delete(id); cache.set(id, v); }
  return v;
}
function cachePut(id, v) {
  cache.set(id, v);
  while (cache.size > CACHE_MAX) cache.delete(cache.keys().next().value);
}
const isTouch = matchMedia('(pointer: coarse)').matches;

// ---------------------------------------------------------------- Zoom
const zoomer = zoom()
  .clickDistance(5)
  .on('zoom', (e) => {
    const kChanged = e.transform.k !== cur.k;
    cur = e.transform;
    viewports.attr('transform', cur);
    if (kChanged) { scaleStrokes(); gData.node().style.setProperty('--k', cur.k); }
    scheduleOverlay();
  })
  .on('end', () => { scheduleOverlay(true); applyWorldLod(); });
mapEl.call(zoomer).on('dblclick.zoom', null);

// Stroked map-space paths: widths come from CSS (read once), divided by the zoom scale.
const stroked = [...document.querySelectorAll('.sphere, .graticule, .borders, .borders-glow, .region-borders, .country-outline, .country-outline-glow, .sel-region-glow, .sel-region')];
for (const el of stroked) el.__sw = parseFloat(getComputedStyle(el).strokeWidth) || 1;
function scaleStrokes() {
  for (const el of stroked) el.style.strokeWidth = `${el.__sw / cur.k}px`;
}

function fitArea() {
  const W = innerWidth, H = innerHeight;
  if (W > 820) {
    const pw = panel.classList.contains('collapsed') ? -24 : panel.offsetWidth || 360;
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
  if (ms === 0 || reducedMotion) mapEl.interrupt('fly').call(zoomer.transform, transform);
  else mapEl.transition('fly').duration(ms).call(zoomer.transform, transform);
}

function targetTransform() {
  if (state.level === 'planet' || !state.country) return fitTransform(SPHERE_BOUNDS, 1);
  if (state.region) return fitTransform(state.region.focus);
  const wf = worldById.get(state.country.id);
  if (wf) return fitTransform(wf.focus);
  if (state.data?.bounds) return fitTransform(state.data.bounds);
  return fitTransform(SPHERE_BOUNDS, 1);
}

$('#zoom-in').onclick = () => mapEl.transition().duration(300).call(zoomer.scaleBy, 1.8);
$('#zoom-out').onclick = () => mapEl.transition().duration(300).call(zoomer.scaleBy, 1 / 1.8);
$('#zoom-home').onclick = () => flyTo(targetTransform(), 600);

// ---------------------------------------------------------------- Data
// All fetching, parsing and projection happens in a worker (src/geo.worker.js).
const geoWorker = new Worker(new URL('./geo.worker.js', import.meta.url), { type: 'module' });
const pending = new Map();
let reqId = 0;
geoWorker.onmessage = ({ data }) => {
  const p = pending.get(data.id);
  pending.delete(data.id);
  if (data.error) p.reject(new Error(data.error));
  else p.resolve(data.result);
};
function geoRequest(kind, file) {
  const url = new URL(`${BASE}data/${file}`, location.href).href;
  return new Promise((resolve, reject) => {
    const id = ++reqId;
    pending.set(id, { resolve, reject });
    geoWorker.postMessage({ id, kind, url });
  });
}

async function loadCountry(id) {
  const hit = cacheGet(id);
  if (hit) return hit;
  const data = await geoRequest('country', `country/${id}.json`);
  data.regionById = new Map(data.regions.map((r) => [r.id, r]));
  cachePut(id, data);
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
  if (!index) return; // boot failed or still loading; boot() applies the route itself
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
    state.data = hasFile ? cacheGet(country.id) : null;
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
// World level of detail: world-lo (≈8.5k points) draws the planet; the detailed world
// (≈27k points) loads in the background and is drawn only when zoomed in past LOD_K.
const LOD_K = 2.2;
const world = { lo: null, hi: null, drawn: null };
function drawWorld(w) {
  // Hit-testing and highlights use the most detailed shapes available.
  worldFeatures = w.countries;
  worldById = new Map(worldFeatures.map((f) => [f.id, f]));
  base.select('.sphere').attr('d', w.sphere);
  base.select('.graticule').attr('d', w.graticule);
}
function applyWorldLod() {
  const want = world.hi && cur.k > homeK * LOD_K ? world.hi : world.lo;
  if (!want || want === world.drawn) return;
  world.drawn = want;
  base.select('.land').attr('d', want.land);
  base.select('.borders').attr('d', want.borders);
  base.select('.borders-glow').attr('d', want.borders);
}

// ---------------------------------------------------------------- Hit-testing
// Pointer → shape in JS: bounding box first, then even-odd point-in-polygon on the
// projected outlines the worker recorded. No hidden DOM paths for the browser to hit-test.
function inShape(h, x, y) {
  const b = h.bbox;
  if (x < b[0] || x > b[2] || y < b[1] || y > b[3]) return false;
  const { xy, starts } = h;
  let inside = false;
  for (let r = 0; r < starts.length; r++) {
    const s = starts[r] * 2, e = (r + 1 < starts.length ? starts[r + 1] : xy.length / 2) * 2;
    for (let i = s, j = e - 2; i < e; j = i, i += 2) {
      const yi = xy[i + 1], yj = xy[j + 1];
      if (yi > y !== yj > y && x < ((xy[j] - xy[i]) * (y - yi)) / (yj - yi) + xy[i]) inside = !inside;
    }
  }
  return inside;
}
function pickShape(list, x, y) {
  let best = null;
  for (const f of list) if (inShape(f.hit, x, y) && (!best || f.area < best.area)) best = f;
  return best;
}
/** What is under a screen point: { kind, d } or null. */
function hitAt(cx, cy) {
  const [x, y] = cur.invert([cx, cy]);
  if (state.level !== 'planet' && state.data?.regions.length) {
    const r = pickShape(state.data.regions, x, y);
    if (r) return { kind: 'region', d: r };
  }
  const c = pickShape(worldFeatures, x, y);
  if (!c) return null;
  if (c.id === state.country?.id && state.data?.regions.length) return null;
  return { kind: 'country', d: c };
}

let pointerDown = false;
mapEl.on('pointerdown.hit', () => { pointerDown = true; setHover(null); hideTooltip(); })
  .on('pointerup.hit pointercancel.hit', () => { pointerDown = false; });
mapEl.node().addEventListener('pointermove', (e) => {
  if (pointerDown || !worldFeatures || e.target.closest('.city')) return;
  const ev = eventAt(cur, e.clientX, e.clientY);
  mapEl.node().classList.toggle('over-event', !!ev);
  if (ev) {
    setHover(null);
    setTooltip(eventPlace(ev), `${t('ev.tip')(ev.n)}${ev.solid ? ` · ${t('ev.tipSolid')(ev.solid)}` : ''} · ${[...ev.cats].map((c) => t('ev.cats')[c]).join(', ')}`);
    moveTooltip(e);
    return;
  }
  const hz = hazardAt(cur, e.clientX, e.clientY);
  mapEl.node().classList.toggle('over-event', !!hz);
  if (hz) {
    setHover(null);
    setTooltip(hz.title, hazardTip(hz, t));
    moveTooltip(e);
    return;
  }
  const h = hitAt(e.clientX, e.clientY);
  mapEl.node().classList.toggle('over-shape', !!h && !(h.kind === 'country' && h.d.id === state.country?.id));
  if (!h) { setHover(null); hideTooltip(); return; }
  if (setHover(h.d, h.kind)) {
    const n = newsCount(h.kind, h.d.id);
    const ne = eventCount(h.kind, h.d.id);
    const extra = (ne ? ` · ${t('ev.tip')(ne)}` : '') + (n ? ` · ${t('news.tip')(n, newsWindowLabel())}` : '');
    if (h.kind === 'region') setTooltip(nm(h.d.properties), (h.d.properties.type || t('level.region')) + extra);
    else {
      const entry = countriesById.get(h.d.id);
      setTooltip(nm(entry || h.d.properties), (entry?.id === state.country?.id ? '' : t('level.country')) + extra);
    }
  }
  moveTooltip(e);
});
mapEl.node().addEventListener('pointerleave', () => { setHover(null); hideTooltip(); });
mapEl.node().addEventListener('click', (e) => {
  if (!worldFeatures || e.target.closest('.city')) return;
  const ev = eventAt(cur, e.clientX, e.clientY);
  if (ev) { openEventGroup(ev); return; }
  const hz = hazardAt(cur, e.clientX, e.clientY);
  if (hz) { openHazard(hz.id); return; }
  const h = hitAt(e.clientX, e.clientY);
  if (!h) return;
  if (h.kind === 'region') {
    if (!(h.d === state.region && state.level === 'region')) navigate(state.country.id, h.d.id);
  } else if (h.d.id !== state.country?.id) navigate(h.d.id);
});

// Hover draws the hovered shape into the highlight layer; the base layer is not touched.
let hovered = null;
function setHover(d, kind) {
  if (hovered === d) return false;
  hovered = d;
  if (d) {
    hoverShape.setAttribute('d', d.d);
    hoverShape.setAttribute('class', `hover-shape kind-${kind}`);
  } else hoverShape.removeAttribute('d');
  return true;
}

// ---------------------------------------------------------------- Dynamic rendering
function render() {
  app.dataset.level = state.level;
  app.dataset.status = state.status;
  document.querySelector('.progress').classList.toggle('active', state.status === 'loading');

  // Regions: one merged tint path + line meshes (hit-testing is done in JS)
  const regions = state.level !== 'planet' && state.data ? state.data.regions : [];
  const showLines = regions.length > 0;
  setD(base.select('.regions-tint'), showLines ? state.data.fill : null);
  setD(base.select('.region-borders'), showLines ? state.data.inner : null);
  setD(base.select('.country-outline'), showLines ? state.data.outline : null);
  setD(base.select('.country-outline-glow'), showLines ? state.data.outline : null);
  app.classList.toggle('has-regions', showLines);

  // Highlight layer
  const wf = state.country && worldById.get(state.country.id);
  setD(hl.select('.sel-country'), state.level !== 'planet' && !showLines && wf ? wf.d : null);
  drawSelectedRegion();
  setHover(null);

  renderCities();
  renderMarks();
  buildLabels();
  scheduleOverlay(true);
  renderChrome();
  renderPanel();
  news.setGeo(state.status === 'ready' && state.country
    ? { countryId: state.country.id, regionId: state.region?.id || null, cityId: state.city?.id || null }
    : state.level === 'planet' ? {} : null);
  const geoKey = `${state.country?.id || ''}|${state.region?.id || ''}|${state.city?.id || ''}`;
  if (geoKey !== lastGeoKey) { lastGeoKey = geoKey; clearResearch(); }
  events.setGeo(state.status === 'ready' && state.country
    ? { countryId: state.country.id, regionId: state.region?.id || null, cityId: state.city?.id || null }
    : state.level === 'planet' ? {} : null, newsState.hours);
  hazards.setHours(newsState.hours);
  drawNews();
  drawEvents();
  drawHazards();
}

// ---------------------------------------------------------------- News layer (backend data)
// Requests go out only when the selected geography or the time window changes (see src/news).
const news = createNewsController((kind) => {
  if (kind === 'coverage') drawNews();
  fillNewsSlot();
});
const newsWindowLabel = () => t('news.windowsLong')[newsState.hours];
function drawNews() {
  renderNewsLayer(gNews, {
    level: state.level,
    countryId: state.country?.id,
    regionId: state.region?.id,
    cityId: state.city?.id,
    worldById,
    regionById: state.data?.regionById,
  });
}
// ---------------------------------------------------------------- Event layer (backend data)
let lastGeoKey = null;
const events = createEventsController((kind) => {
  if (kind === 'map' || kind === 'focus') drawEvents();
  fillNewsSlot();
});
function drawEvents() {
  renderEventsLayer(gEvents, {
    level: state.level,
    countryId: state.country?.id,
    regionId: state.region?.id,
    cityId: state.city?.id,
    regionById: state.data?.regionById,
  });
}
// ---------------------------------------------------------------- Hazard layer (official feeds)
const hazards = createHazardsController((kind) => {
  if (kind === 'map' || kind === 'detail') drawHazards();
  fillNewsSlot();
});
function drawHazards() {
  const f = state.level !== 'planet' && state.country && worldById?.get(state.country.id);
  let clip = null;
  if (f) {
    const [x0, y0, x1, y1] = f.hit.bbox;
    const mx = Math.max(15, (x1 - x0) / 2), my = Math.max(15, (y1 - y0) / 2);
    clip = [x0 - mx, y0 - my, x1 + mx, y1 + my];
  }
  renderHazardsLayer(gHazards, clip);
}
function openHazard(id) {
  if (evState.tab !== 'hazards') setTab('hazards');
  if (evState.detail) events.close();
  if (panel.classList.contains('collapsed')) setPanelCollapsed(false, false);
  hazards.open(id);
}
/** Point (projected map space) inside the selected country's outline. */
const inCountry = (x, y) => {
  const f = state.country && worldById.get(state.country.id);
  return !!f && inShape(f.hit, x, y);
};

const nameOf = (kind, id) => {
  if (kind === 'country') return nm(countriesById.get(id));
  if (kind === 'region') return nm(state.data?.regionById?.get(id)?.properties);
  return nm(state.data?.cities.find((c) => c.id === id));
};
const eventPlace = (g) =>
  (g.cityId && nameOf('city', g.cityId)) || (g.precision !== 'city' && g.regionId && nameOf('region', g.regionId)) || (g.place || '').split(',')[0];
/** A marker was clicked: list its events in the panel (one event: open it). */
function openEventGroup(g) {
  if (evState.tab !== 'events') setTab('events');
  if (panel.classList.contains('collapsed')) setPanelCollapsed(false, false);
  events.focus({ key: g.key, label: eventPlace(g), ids: g.ids });
  if (g.n === 1) events.open(g.ids[0]);
}

function fillNewsSlot() {
  const slot = panelInner.querySelector('#news-slot');
  if (!slot || !index) return;
  const ctx = {
    t, esc, fmt, lang: getLang(), hashFor, nameOf, hours: newsState.hours,
    level: state.level, countryId: state.country?.id, regionId: state.region?.id, cityId: state.city?.id,
  };
  const nEv = evState.list.status === 'ready' ? evState.list.total : null;
  const nNews = newsState.articles.status === 'ready' ? newsState.articles.total : null;
  const hzCtx = { ...ctx, inCountry };
  const tab = (id, n) => `<button type="button" role="tab" data-dtab="${id}" aria-selected="${evState.tab === id}" class="${evState.tab === id ? 'on' : ''}">${esc(t('tabs')[id])}${n != null ? ` <b>${fmt(n)}</b>` : ''}</button>`;
  const seg = `<div class="seg" role="group" aria-label="${esc(t('news.window'))}">${[1, 24, 168].map((h) => `<button type="button" data-news-hours="${h}" class="${h === newsState.hours ? 'on' : ''}">${esc(t('news.windows')[h])}</button>`).join('')}</div>`;
  const scroll = panelInner.scrollTop;
  const scope = state.city ? nm(state.city) : state.region ? nm(state.region.properties) : state.country ? nm(state.country) : t('earth');
  const typing = slot.contains(document.activeElement) && document.activeElement.name === 'q' && slot.querySelector('.slot-body');
  let body;
  if (evState.detail) body = eventsSectionHtml({ ...ctx, seg });
  else if (researchActive()) body = researchResultsHtml({ ...ctx, scope });
  else body = `<div class="dtabs" role="tablist">${tab('events', nEv)}${tab('news', nNews)}${tab('hazards', null)}</div>` +
    (evState.tab === 'events' ? eventsSectionHtml({ ...ctx, seg }) : evState.tab === 'hazards' ? seg + hazardsSectionHtml(hzCtx) : newsSectionHtml(ctx));
  if (typing) {
    // Keep the search field (and what is being typed) while results update below it.
    slot.querySelector('.slot-body').innerHTML = body;
  } else {
    slot.innerHTML = researchFormHtml(ctx) + `<div class="slot-body">${body}</div>`;
  }
  panelInner.scrollTop = scroll;
}

// Region level of detail: the selected region is drawn from its own detailed file once loaded.
const regionDetail = new Map(); // df → d, bounded
function drawSelectedRegion() {
  const r = state.region;
  const d = r ? regionDetail.get(r.properties.df) || r.d : null;
  setD(hl.select('.sel-region-fill'), d);
  setD(hl.select('.sel-region-glow'), d);
  setD(hl.select('.sel-region'), d);
  if (r && !regionDetail.has(r.properties.df) && !r._loading) {
    r._loading = true;
    geoRequest('region', `region/${r.properties.df}.json`)
      .then(({ d: detail }) => {
        regionDetail.set(r.properties.df, detail);
        if (regionDetail.size > 40) regionDetail.delete(regionDetail.keys().next().value);
        if (state.region === r) drawSelectedRegion();
      })
      .catch(() => {}) // keep the country-level outline
      .finally(() => { r._loading = false; });
  }
}

/** Set a path's d only when it changes: rewriting a long path string forces a full re-parse. */
function setD(sel, d) {
  const n = sel.node();
  if (n.__d === d) return;
  n.__d = d;
  if (d) n.setAttribute('d', d); else n.removeAttribute('d');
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
      e.append('circle').attr('class', 'halo');
      e.append('circle').attr('class', 'dot');
      e.append('text').attr('class', 'city-label').attr('x', 8).attr('dy', '0.35em');
      return e;
    })
    .classed('cap', (d) => d.cap === 2)
    .classed('cap1', (d) => d.cap === 1)
    .classed('selected', (d) => d === state.city);
  g.select('.dot').attr('r', (d) => (d.cap === 2 ? 4 : d.cap === 1 ? 3.2 : 2.5));
  g.select('.halo').attr('r', (d) => (d.cap === 2 ? 8 : 0));
  g.select('text').text((d) => { d._lw = undefined; return nm(d); }).each(function () { this.__shown = undefined; });
  g.on('pointerenter', (e, d) => { setTooltip(nm(d), d.cap === 2 ? t('cap2') : t('level.city')); moveTooltip(e); })
    .on('pointermove', moveTooltip)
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
    .order() // DOM order = label priority; the collision pass walks the DOM
    .attr('class', (d) => `clabel ml${Math.min(6, Math.max(2, Math.floor(d.ml)))}${d.self ? ' self' : ''}`)
    .text((d) => d.text)
    .each(function () { this.__shown = undefined; });

  regionLabelData = state.level !== 'planet' && state.data
    ? state.data.regions
        .map((r) => ({ id: r.id, text: nm(r.properties), p: r.lp, refW: r.refW, area: r.properties.area, sel: r === state.region }))
        .sort((a, b) => b.sel - a.sel || b.area - a.area)
    : [];
  gRegionLabels
    .selectAll('text')
    .data(regionLabelData, (d) => d.id)
    .join('text')
    .order()
    .attr('class', 'rlabel')
    .classed('sel', (d) => d.sel)
    .text((d) => d.text)
    .each(function () { this.__shown = undefined; });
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
const fmtT = (x, y) => `translate(${x.toFixed(1)},${y.toFixed(1)})`;
/** Show or hide a label; only touches the DOM when the state actually changes. */
function setShown(node, show) {
  if (node.__shown === show) return;
  node.__shown = show;
  node.classList.toggle('hidden', !show);
}

function updateOverlay(collide) {
  const k = cur.k;
  const W = innerWidth, H = innerHeight;
  const zl = Math.log2(k / homeK);
  const X = (p) => cur.applyX(p[0]), Y = (p) => cur.applyY(p[1]);
  const countryNodes = gCountryLabels.node().childNodes;
  const regionNodes = gRegionLabels.node().childNodes;
  const cityNodes = gCities.node().childNodes;

  // Markers always move with the map (there are few of them).
  for (const n of cityNodes) n.setAttribute('transform', fmtT(X(n.__data__.p), Y(n.__data__.p)));
  for (const n of gMarks.node().childNodes) n.setAttribute('transform', fmtT(X(n.__data__.p), Y(n.__data__.p)));

  if (!collide) {
    // Between collision passes, move only the labels that are on screen.
    for (const n of countryNodes) if (n.__shown) n.setAttribute('transform', fmtT(X(n.__data__.p), Y(n.__data__.p)));
    for (const n of regionNodes) if (n.__shown) n.setAttribute('transform', fmtT(X(n.__data__.p), Y(n.__data__.p)));
    return;
  }

  const boxes = [];
  const fits = (x, y, w, h) => {
    if (x + w < 0 || x - w > W || y < -h || y > H + h) return false;
    const b = [x - w / 2 - 3, y - h / 2 - 2, x + w / 2 + 3, y + h / 2 + 2];
    for (const o of boxes) if (b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]) return false;
    boxes.push(b);
    return true;
  };

  // City labels and markers take priority in region view.
  const cities = [];
  for (const n of cityNodes) {
    const d = n.__data__;
    const x = X(d.p), y = Y(d.p);
    boxes.push([x - 4, y - 4, x + 4, y + 4]);
    cities.push({ n, d, x, y });
  }
  cities.sort((a, b) => (b.d === state.city) - (a.d === state.city) || b.d.cap - a.d.cap || a.d.rank - b.d.rank);
  for (const c of cities) {
    const w = (c.d._lw ??= nm(c.d).length * charW(12) + 4);
    // Label sits to the right of the dot.
    setShown(c.n.lastChild, fits(c.x + 8 + w / 2, c.y, w, 14) || c.d === state.city);
  }

  // Region labels (data is pre-sorted: selected first, then by area)
  for (const n of regionNodes) {
    const d = n.__data__;
    const x = X(d.p), y = Y(d.p);
    const size = d.sel ? 13 : 11;
    const w = d.text.length * charW(size) * 1.1;
    const big = d.refW * k > w * 0.7;
    const show = (big || d.sel) && fits(x, y, w, size + 2);
    setShown(n, show);
    if (show) n.setAttribute('transform', fmtT(x, y));
  }

  // Country labels: Natural Earth MIN_LABEL rank gates by zoom, then collision.
  const threshold = 3.4 + zl * 1.5;
  for (const n of countryNodes) {
    const d = n.__data__;
    // Skip specks (small islands) until they are big enough on screen to read as land.
    let show = d.self || (d.ml <= threshold && d.area * k * k >= 60);
    if (show) {
      const x = X(d.p), y = Y(d.p);
      const size = d.ml < 3 ? 12 : d.ml < 4 ? 11 : 10;
      show = fits(x, y, d.text.length * charW(size) * 1.15, size + 2);
      if (show) n.setAttribute('transform', fmtT(x, y));
    }
    setShown(n, show);
  }
}

// ---------------------------------------------------------------- Tooltip / toast
// Content is rewritten only when the hovered object changes; its size is measured then,
// and the position is applied once per frame however many pointer events arrive.
let tipW = 0, tipH = 0, tipX = 0, tipY = 0, tipRaf = 0;
function setTooltip(title, sub) {
  if (isTouch) return;
  tooltip.innerHTML = `<b>${esc(title)}</b>${sub ? `<span>${esc(sub)}</span>` : ''}`;
  tooltip.hidden = false;
  tipW = tooltip.offsetWidth;
  tipH = tooltip.offsetHeight;
}
function moveTooltip(e) {
  if (isTouch || tooltip.hidden) return;
  tipX = e.clientX; tipY = e.clientY;
  if (tipRaf) return;
  tipRaf = requestAnimationFrame(() => {
    tipRaf = 0;
    const x = Math.min(tipX + 14, innerWidth - tipW - 8);
    const y = Math.min(tipY + 16, innerHeight - tipH - 8);
    tooltip.style.transform = `translate(${x}px,${y}px)`;
  });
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
    <div class="lg"><i class="sw sw-nr"></i>${esc(t('legend.newsArea'))}</div>
    <div class="lg"><i class="sw sw-nd"></i>${esc(t('legend.newsPoint'))}</div>
    <div class="lg"><i class="sw sw-ev solid"></i>${esc(t('legend.evSolid'))}</div>
    <div class="lg"><i class="sw sw-ev"></i>${esc(t('legend.evHollow'))}</div>
    <div class="lg"><i class="sw hz-sw sh-ring fam-quake"></i>${esc(t('hz.cls').official_measurement)}</div>
    <div class="lg"><i class="sw hz-sw sh-tri fam-water"></i>${esc(t('hz.cls').official_alert)}</div>
    <div class="lg"><i class="sw hz-sw sh-sq fam-fire"></i>${esc(t('hz.cls').official_record)}</div>
    <div class="legend-note">${esc(t('legendNote'))}</div>`;
  $('#demo-badge').textContent = t('demo');
  searchInput.placeholder = t('searchPh');
  $('#lang').textContent = getLang() === 'ru' ? 'EN' : 'RU';
  $('#lang').title = getLang() === 'ru' ? 'Switch to English' : 'Переключить на русский';
  const pt = $('#panel-toggle');
  pt.title = pt.ariaLabel = panel.classList.contains('collapsed') ? t('showPanel') : t('hidePanel');
}

// ---------------------------------------------------------------- Panel
const kv = (rows) =>
  `<dl class="kv">${rows.filter((r) => r[1] != null && r[1] !== '').map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join('')}</dl>`;
const note = (text, kind = 'info') => `<div class="note note-${kind}"><i></i><p>${esc(text)}</p></div>`;
const provenance = () => `<p class="prov">${esc(t('provenance'))}</p>`;
// Filled by fillNewsSlot() with backend data (news mentions), independently of the rest of the panel.
const reserved = () => '<div id="news-slot"></div>';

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
      ${reserved()}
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
      ])}
      ${reserved()}`;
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
    html += provenance();
  } else if (s.level === 'region') {
    const r = s.region;
    const cities = visibleCities();
    html = `
      ${head('region', nm(r.properties), altName(r.properties) || (r.properties.local !== r.properties.name ? r.properties.local : ''), true)}
      ${kv([
        [t('country'), `<a href="${hashFor(s.country.id)}">${esc(nm(s.country))}</a>`],
        [t('type'), esc(r.properties.type)],
        [t('iso'), esc(r.properties.iso)],
      ])}
      ${reserved()}`;
    html += cities.length ? cityList(cities, s.country.id) + `<p class="p-cov">${esc(t('coverageNote')(cities.length))}</p>` : note(t('unavailCities'), 'warn');
    html += provenance();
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
      ${reserved()}
      ${note(t('cityPlaceholder'), 'info')}
      ${provenance()}`;
  }
  panelInner.innerHTML = html;
  panelInner.scrollTop = 0;
  fillNewsSlot();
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
  if (e.target.closest('[data-retry]')) applyRoute();
  const win = e.target.closest('[data-news-hours]');
  if (win) {
    news.setHours(Number(win.dataset.newsHours));
    events.setGeo(evState.geo, newsState.hours);
    hazards.setHours(newsState.hours);
  }
  const tabBtn = e.target.closest('[data-dtab]');
  if (tabBtn) { setTab(tabBtn.dataset.dtab); fillNewsSlot(); }
  const cat = e.target.closest('[data-ev-cat]');
  if (cat) events.toggleCat(cat.dataset.evCat);
  if (e.target.closest('[data-ev-retry]')) events.retry();
  if (e.target.closest('[data-ev-more]')) events.loadMore();
  const open = e.target.closest('[data-ev-open]');
  if (open) events.open(open.dataset.evOpen);
  if (e.target.closest('[data-ev-close]')) events.close();
  if (e.target.closest('[data-ev-unfocus]')) events.focus(null);
  if (e.target.closest('[data-rs-close]')) { clearResearch(); fillNewsSlot(); }
  const hzOpen = e.target.closest('[data-hz-open]');
  if (hzOpen) hazards.open(hzOpen.dataset.hzOpen);
  if (e.target.closest('[data-hz-close]')) hazards.close();
  if (e.target.closest('[data-hz-retry]')) hazards.retry();
  if (e.target.closest('[data-rs-ai]')) runSynthesis(fillNewsSlot);
  if (e.target.closest('[data-news-retry]')) news.retry();
  if (e.target.closest('[data-news-more]')) news.loadMore();
});
panelInner.addEventListener('change', (e) => {
  if (e.target.closest('[data-hz-toggle]')) hazards.toggle();
});
panelInner.addEventListener('submit', (e) => {
  const form = e.target.closest('[data-rs-form]');
  if (!form) return;
  e.preventDefault();
  runResearch(form.elements.q.value, evState.geo, newsState.hours, getLang(), fillNewsSlot);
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
  if (parts.length === 2) setHover(state.data?.regionById?.get(parts[1]) || null, 'region');
  if (parts.length === 3) {
    gCities.selectAll('g.city').classed('hover', (d) => d.id === parts[2]);
  }
});
panelInner.addEventListener('pointerout', (e) => {
  if (!e.target.closest('.p-list a')) return;
  setHover(null);
  gCities.selectAll('g.city').classed('hover', false);
});

function setPanelCollapsed(on, refit = true) {
  panel.classList.toggle('collapsed', on);
  app.classList.toggle('panel-off', on && innerWidth > 820);
  const btn = $('#panel-toggle');
  btn.setAttribute('aria-expanded', String(!on));
  btn.title = btn.ariaLabel = on ? t('showPanel') : t('hidePanel');
  if (innerWidth > 820) localStorage.setItem('pis-panel', on ? 'off' : 'on');
  if (refit) setTimeout(() => { updateZoomExtent(); flyTo(targetTransform(), 400); }, 260);
}
$('#panel-grip').onclick = () => setPanelCollapsed(!panel.classList.contains('collapsed'));
$('#panel-toggle').onclick = () => setPanelCollapsed(!panel.classList.contains('collapsed'));
// Desktop: remember whether the panel was hidden.
if (innerWidth > 820 && localStorage.getItem('pis-panel') === 'off') setPanelCollapsed(true, false);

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
  else if (e.key === 'Escape' && !typing) {
    if (evState.detail) events.close();
    else if (hzState.detail) hazards.close();
    else if (evState.focus) events.focus(null);
    else up();
  }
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
    const [idx, lo] = await Promise.all([geoRequest('json', 'index.json'), geoRequest('world', 'world-lo.json')]);
    index = idx;
    countriesById = new Map(index.countries.map((c) => [c.id, c]));
    world.lo = lo;
    drawWorld(lo);
    applyWorldLod();
  } catch (err) {
    console.error(err);
    app.dataset.status = 'error';
    panelInner.innerHTML = `${note(t('errorTitle') + '. ' + t('errorText'), 'error')}<button class="btn" type="button" onclick="location.reload()">${esc(t('retry'))}</button>`;
    return;
  }
  updateZoomExtent();
  mapEl.call(zoomer.transform, fitTransform(SPHERE_BOUNDS, 1));
  app.classList.add('ready');
  await applyRoute();
  // Detailed world in the background; swapped in when zoomed in.
  geoRequest('world', 'world.json').then((hi) => {
    world.hi = hi;
    drawWorld(hi);
    applyWorldLod();
    if (state.level !== 'planet') render();
    else { buildLabels(); scheduleOverlay(true); }
  }).catch((err) => console.warn('Detailed world unavailable; staying on the light version.', err));
}
boot();
