// Natural-hazard layer (plan v1.1, sections 19.2 and 22): points from official feeds, drawn in
// their own group inside `layer-data`, below news and events. The source class is shown by the
// marker's shape (not only colour): ring = scientific measurement (USGS), triangle = official
// alert (GDACS), square = agency catalogue record (EONET). Colour = hazard family; a thick
// outline = orange/red alert. Fetch policy as for events: only when the time window changes,
// cached for a minute, refreshed every 5 minutes; details on open only.
import { getHazard, getMapHazards } from '../api/hazards.js';
import { projection } from '../geo.js';

const TTL_MS = 60_000;
const REFRESH_MS = 5 * 60_000;

export const FAMILY = {
  earthquake: 'quake', tsunami: 'quake',
  wildfire: 'fire', wildfire_smoke: 'fire', extreme_heat: 'fire',
  flood: 'water', flash_flood: 'water',
  tropical_cyclone: 'storm', severe_storm: 'storm', dust_storm: 'storm', extreme_cold: 'storm',
  drought: 'dry',
  volcanic_activity: 'geo', landslide: 'geo', avalanche: 'geo',
};
export const SHAPE = { official_measurement: 'ring', official_alert: 'tri', official_record: 'sq' };

export const hzState = {
  on: localStorage.getItem('pis-hazards') !== 'off',
  map: { status: 'idle', hours: null, data: null, offline: false },
  detail: null, // { id, status, data, offline }
};

let drawn = [];

export function createHazardsController(onUpdate) {
  const cache = new Map();
  let ctrlMap = null, ctrlDetail = null, hours = 24;

  async function load(force = false) {
    const m = hzState.map;
    if (!force && m.hours === hours && m.status !== 'error') return;
    ctrlMap?.abort();
    m.hours = hours;
    const hit = cache.get(hours);
    if (!force && hit && Date.now() - hit.t < TTL_MS) {
      Object.assign(m, { data: hit.data, status: 'ready' });
      onUpdate('map');
      return;
    }
    const ac = (ctrlMap = new AbortController());
    m.status = 'loading';
    onUpdate('map');
    try {
      const data = await getMapHazards({ hours }, ac.signal);
      if (ac.signal.aborted || m.hours !== hours) return;
      cache.set(hours, { t: Date.now(), data });
      Object.assign(m, { data, status: 'ready', offline: false });
    } catch (err) {
      if (ac.signal.aborted || m.hours !== hours) return;
      Object.assign(m, { status: 'error', offline: !!err.offline });
    }
    onUpdate('map');
  }

  async function open(id) {
    ctrlDetail?.abort();
    const ac = (ctrlDetail = new AbortController());
    hzState.detail = { id, status: 'loading', data: null, offline: false };
    onUpdate('detail');
    try {
      const data = await getHazard(id, ac.signal);
      if (ac.signal.aborted || hzState.detail?.id !== id) return;
      Object.assign(hzState.detail, { status: 'ready', data });
    } catch (err) {
      if (ac.signal.aborted || hzState.detail?.id !== id) return;
      Object.assign(hzState.detail, { status: 'error', offline: !!err.offline });
    }
    onUpdate('detail');
  }

  function close() {
    ctrlDetail?.abort();
    hzState.detail = null;
    onUpdate('detail');
  }

  setInterval(() => { if (!document.hidden && hzState.on) load(true); }, REFRESH_MS);

  return {
    setHours(h) { hours = h; if (hzState.on) load(); },
    toggle() {
      hzState.on = !hzState.on;
      localStorage.setItem('pis-hazards', hzState.on ? 'on' : 'off');
      if (hzState.on) load();
      onUpdate('map');
    },
    retry: () => load(true),
    open,
    close,
  };
}

const radius = (it) => {
  if (it.hazard_type === 'earthquake' && it.magnitude != null) return Math.max(3.5, Math.min(9, 3.5 + (it.magnitude - 2.5) * 1.3));
  return it.alert_level === 'red' ? 7.5 : it.alert_level === 'orange' ? 6.5 : 5;
};

function shapePath(shape, r) {
  const f = (v) => v.toFixed(1);
  if (shape === 'tri') return `M0,${f(-r * 1.05)}L${f(r)},${f(r * 0.75)}L${f(-r)},${f(r * 0.75)}Z`;
  if (shape === 'sq') { const s = r * 0.8; return `M${f(-s)},${f(-s)}H${f(s)}V${f(s)}H${f(-s)}Z`; }
  return `M${f(-r)},0A${f(r)},${f(r)} 0 1,0 ${f(r)},0A${f(r)},${f(r)} 0 1,0 ${f(-r)},0Z`;
}

/** Items in the current scope: all on the planet; in a country view, points inside it. */
export function hazardsInScope(ctx) {
  const items = hzState.map.data?.items || [];
  if (!ctx.countryId || !ctx.inCountry) return items;
  return items.filter((it) => {
    const p = projection(it.geometry.coordinates);
    return p && ctx.inCountry(p[0], p[1]);
  });
}

/**
 * clip: [x0, y0, x1, y1] in projected map space, or null. Every marker is restyled on each zoom
 * step (constant screen size through --k), so outside the planet view only the surroundings of
 * the selected country are drawn: a full set costs ~50% more style work when zooming a country.
 */
export function renderHazardsLayer(g, clip = null) {
  const m = hzState.map;
  const items = hzState.on && m.data ? m.data.items : [];
  const sel = hzState.detail?.id;
  drawn = [];
  for (const it of items) {
    const p = projection(it.geometry.coordinates);
    if (!p) continue;
    if (clip && (p[0] < clip[0] || p[0] > clip[2] || p[1] < clip[1] || p[1] > clip[3]) && it.id !== sel) continue;
    drawn.push({ it, p, r: radius(it), shape: SHAPE[it.source_class] || 'sq', fam: FAMILY[it.hazard_type] || 'other' });
  }
  g.classed('stale', m.status === 'loading');
  g.selectAll('g.hz')
    .data(drawn, (d) => d.it.id)
    .join((e) => {
      const n = e.append('g');
      n.append('path').attr('class', 'hz-o');
      return n;
    })
    .attr('class', (d) => `hz fam-${d.fam} sh-${d.shape}${d.it.alert_level ? ` al-${d.it.alert_level}` : ''}${d.it.active ? '' : ' past'}${d.it.id === sel ? ' sel' : ''}`)
    .attr('transform', (d) => `translate(${d.p[0].toFixed(2)},${d.p[1].toFixed(2)})`)
    .select('path')
    .attr('d', (d) => shapePath(d.shape, d.r));
}

/** Marker under a screen point (cur: the d3 zoom transform), nearest first. */
export function hazardAt(cur, cx, cy) {
  let best = null, bestD = Infinity;
  for (const d of drawn) {
    const [x, y] = cur.apply(d.p);
    const dist = Math.hypot(x - cx, y - cy);
    if (dist <= d.r + 4 && dist < bestD) { best = d; bestD = dist; }
  }
  return best?.it || null;
}

// ---------------------------------------------------------------- panel
const safeUrl = (u) => (/^https?:\/\//i.test(u || '') ? u : null);
const utc = (iso) => (iso ? `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC` : '');

export const swatch = (it) => `<i class="hz-sw fam-${FAMILY[it.hazard_type] || 'other'} sh-${SHAPE[it.source_class] || 'sq'}${it.alert_level ? ` al-${it.alert_level}` : ''}"></i>`;

function magText(it, t) {
  if (it.magnitude == null) return null;
  if (it.hazard_type === 'earthquake') return `M ${it.magnitude.toFixed(1)}`;
  const unit = t('hz.units')[it.magnitude_unit] || it.magnitude_unit || '';
  return `${Math.round(it.magnitude).toLocaleString()} ${unit}`.trim();
}

export function hazardTip(it, t) {
  return [t('hz.types')[it.hazard_type] || it.hazard_type, t('hz.cls')[it.source_class], magText(it, t),
    it.alert_level ? t('hz.alert')(t('hz.alerts')[it.alert_level]) : null].filter(Boolean).join(' · ');
}

function rowHtml(it, ctx) {
  const { t, esc } = ctx;
  const meta = [t('hz.cls')[it.source_class], magText(it, t), it.alert_level ? t('hz.alerts')[it.alert_level] : null,
    it.active ? t('hz.ongoing') : utc(it.last_activity_at)].filter(Boolean).map(esc).join(' · ');
  return `<li><button type="button" class="ev-row hz-row" data-hz-open="${esc(it.id)}">${swatch(it)}
    <span class="ev-t">${esc(t('hz.types')[it.hazard_type] || it.hazard_type)} · ${esc(it.title)}</span>
    <span class="ev-m">${meta}</span></button></li>`;
}

const LIST_MAX = 60;

/** ctx: { t, esc, fmt, countryId, inCountry, scope } */
export function hazardsSectionHtml(ctx) {
  if (hzState.detail) return hazardCardHtml(ctx);
  const { t, esc, fmt } = ctx;
  const m = hzState.map;
  const toggle = `<label class="hz-toggle"><input type="checkbox" data-hz-toggle ${hzState.on ? 'checked' : ''}/> ${esc(t('hz.show'))}</label>`;
  const legend = `<p class="hz-legend">${['official_measurement', 'official_alert', 'official_record'].map((c) => `<span>${swatch({ hazard_type: 'other', source_class: c })}${esc(t('hz.cls')[c])}</span>`).join('')}</p>`;
  if (!hzState.on) return `<section class="news hz">${toggle}${legend}<p class="news-empty">${esc(t('hz.off'))}</p></section>`;
  if (m.status === 'error') {
    return `<section class="news hz">${toggle}<div class="note note-warn"><i></i><p>${esc(m.offline ? t('ev.offline') : t('hz.error'))} <button type="button" class="link" data-hz-retry>${esc(t('rs.ai').retry)}</button></p></div></section>`;
  }
  if (!m.data) return `<section class="news hz">${toggle}<div class="news-skel ev-skel"><i></i><i></i><i></i></div></section>`;
  const items = hazardsInScope(ctx);
  const rows = items.slice(0, LIST_MAX).map((it) => rowHtml(it, ctx)).join('');
  return `<section class="news hz">
    ${toggle}${legend}
    <h3>${esc(t('hz.title'))} <span class="count">${fmt(items.length)}</span></h3>
    ${rows ? `<ol class="ev-list">${rows}</ol>` : `<p class="news-empty">${esc(ctx.countryId ? t('hz.noneHere') : t('hz.none'))}</p>`}
    ${items.length > LIST_MAX ? `<p class="news-cov">${esc(t('rs.shown')(LIST_MAX, items.length))}</p>` : ''}
    <p class="news-cov">${esc(t('hz.note'))} ${esc(m.data.meta.sources.join(', '))}.</p>
  </section>`;
}

const MEAS = ['depth_km', 'mag_type', 'review_status', 'tsunami_flag', 'felt_reports', 'pager_alert', 'severity_text',
  'population_text', 'episode_id', 'calculation_type', 'track_points'];

function hazardCardHtml(ctx) {
  const { t, esc } = ctx;
  const d = hzState.detail;
  const back = `<button type="button" class="p-back" data-hz-close>← ${esc(t('hz.title'))}</button>`;
  if (d.status === 'loading') return `<section class="news hz">${back}<div class="news-skel ev-skel"><i></i><i></i></div></section>`;
  if (d.status === 'error') return `<section class="news hz">${back}<div class="note note-warn"><i></i><p>${esc(d.offline ? t('ev.offline') : t('hz.error'))}</p></div></section>`;
  const h = d.data;
  const val = (k, v) => (typeof v === 'boolean' ? (v ? t('hz.yes') : t('hz.no')) : k === 'depth_km' ? `${v} ${t('hz.km')}` : String(v));
  const meas = MEAS.filter((k) => h.measurements[k] != null && h.measurements[k] !== '')
    .map((k) => `<dt>${esc(t('hz.meas')[k] || k)}</dt><dd>${esc(val(k, h.measurements[k]))}</dd>`).join('');
  const srcs = h.sources.filter((s) => safeUrl(s.url)).map((s) => `<a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer nofollow">${esc(s.id)}</a>`).join(', ');
  const link = safeUrl(h.url);
  const mag = magText(h, t);
  return `<section class="news hz ev-card">
    ${back}
    <div class="ev-tag">${swatch(h)}${esc(t('hz.types')[h.hazard_type] || h.hazard_type)}</div>
    <h2 class="ev-h">${esc(h.title)}</h2>
    <p class="hz-badges"><span class="hz-cls">${esc(t('hz.cls')[h.source_class] || h.source_class)}</span>
      <span class="ev-st st-${esc(h.evidence_status)}" title="${esc(t('ev.statusHint')[h.evidence_status] || '')}">${esc(t('ev.status')[h.evidence_status] || h.evidence_status)}</span>
      ${h.alert_level ? `<span class="hz-al al-${esc(h.alert_level)}">${esc(t('hz.alert')(t('hz.alerts')[h.alert_level]))}</span>` : ''}</p>
    <div class="note note-info ev-reason"><i></i><p>${esc(t('hz.clsHint')[h.source_class] || '')}</p></div>
    <dl class="kv ev-kv">
      ${mag ? `<dt>${esc(t('hz.magnitude'))}</dt><dd>${esc(mag)}${h.hazard_type === 'earthquake' && h.magnitude_unit?.includes('(') ? ` <span class="dim">${esc(h.magnitude_unit)}</span>` : ''}</dd>` : ''}
      <dt>${esc(t('hz.period'))}</dt><dd>${esc(utc(h.started_at))}${h.ended_at && h.ended_at !== h.started_at ? ` — ${esc(utc(h.ended_at))}` : h.ended_at ? '' : ` — ${esc(t('hz.ongoing'))}`}</dd>
      ${h.location_name ? `<dt>${esc(t('hz.place'))}</dt><dd>${esc(h.location_name)} <span class="dim">(${esc(t('hz.precision')[h.location_precision] || h.location_precision)})</span></dd>` : ''}
      ${h.source_updated_at ? `<dt>${esc(t('hz.updated'))}</dt><dd>${esc(utc(h.source_updated_at))}</dd>` : ''}
      ${meas}
      <dt>${esc(t('hz.source'))}</dt><dd>${esc(h.source_name || h.provider)}${srcs ? ` · ${srcs}` : ''}</dd>
    </dl>
    ${link ? `<p><a class="n-title" href="${esc(link)}" target="_blank" rel="noopener noreferrer nofollow">${esc(t('hz.open'))}</a></p>` : ''}
    ${h.known_reporting_gaps ? `<p class="news-cov">${esc(t('hz.gaps'))}: ${esc(h.known_reporting_gaps)}</p>` : ''}
    ${h.attribution ? `<p class="news-cov">${esc(h.attribution)}</p>` : ''}
  </section>`;
}
