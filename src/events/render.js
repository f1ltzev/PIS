// Drawing for the event layer: diamond markers in their own group inside `layer-data` (keyed
// joins, at most one marker per place, bounded by the API's 300 features) and the panel's events
// section and event card (HTML). Markers are not DOM-interactive: main.js hit-tests them in
// screen space, like the map shapes, before shapes.
import { projection } from '../geo.js';
import { CATEGORIES, evState } from './state.js';

const MIN_R = 4;
const MAX_R = 9;
const SEVERITY = ['conflict', 'protest', 'coercion', 'tension', 'aid']; // dominant colour of a mixed group

let groups = [];

/** Marker groups drawn last; used by main.js for hit-testing and the tooltip. */
export const eventGroups = () => groups;

const pass = (it) => !evState.cats.size || evState.cats.has(it.category);

/**
 * ctx: { level, countryId, regionId, cityId, regionById }
 * One marker per place: city-level events at the map city (or the provider's point), region-level
 * events of the shown region at the region's label point. Country-level events are never drawn.
 */
export function renderEventsLayer(g, ctx) {
  const m = evState.map;
  const data = m.status === 'ready' || (m.status === 'loading' && m.data) ? m.data : null;
  const byKey = new Map();
  if (data && data.level === 'country' && data.country_id === ctx.countryId && ctx.level !== 'planet') {
    for (const it of data.items) {
      if (!pass(it) || (ctx.regionId && it.region_id !== ctx.regionId)) continue;
      let key, p;
      if (it.geometry) {
        const [lon, lat] = it.geometry.coordinates;
        key = it.city_id ? `c:${it.city_id}` : `p:${lon.toFixed(2)},${lat.toFixed(2)}`;
        p = projection([lon, lat]);
      } else if (it.region_id) {
        // Region-level events: in the country view at every region, in a region view at that region.
        key = `r:${it.region_id}`;
        p = ctx.regionById?.get(it.region_id)?.lp;
      }
      if (!p) continue;
      let gr = byKey.get(key);
      if (!gr) byKey.set(key, (gr = { key, p, ids: [], items: [], n: 0, solid: 0, cats: new Set(), place: it.location_name, precision: it.location_precision, cityId: it.city_id, regionId: it.region_id }));
      gr.ids.push(it.id);
      gr.items.push(it);
      gr.n++;
      gr.cats.add(it.category);
      if (it.status === 'corroborated') gr.solid++;
    }
  }
  groups = [...byKey.values()];
  const max = Math.max(1, ...groups.map((d) => d.n));
  for (const d of groups) {
    d.r = MIN_R + (MAX_R - MIN_R) * Math.sqrt(d.n / max);
    d.cat = SEVERITY.find((c) => d.cats.has(c));
  }
  const focus = evState.focus?.key;
  g.classed('stale', m.status === 'loading');
  g.selectAll('g.ev')
    .data(groups, (d) => d.key)
    .join((e) => {
      const n = e.append('g');
      n.append('path');
      return n;
    })
    .attr('class', (d) => `ev cat-${d.cat}${d.solid ? ' solid' : ''}${d.key === focus ? ' sel' : ''}`)
    .attr('transform', (d) => `translate(${d.p[0].toFixed(2)},${d.p[1].toFixed(2)})`)
    .select('path')
    .attr('d', (d) => { const r = d.r.toFixed(1); return `M0,-${r}L${r},0L0,${r}L-${r},0Z`; });
}

/** Marker under a screen point (cur: the d3 zoom transform), nearest first. */
export function eventAt(cur, cx, cy) {
  let best = null, bestD = Infinity;
  for (const d of groups) {
    const [x, y] = cur.apply(d.p);
    const dist = Math.hypot(x - cx, y - cy);
    if (dist <= d.r + 4 && dist < bestD) { best = d; bestD = dist; }
  }
  return best;
}

/** Event count for a country (planet view) or region (country view), for tooltips and tabs. */
export function eventCount(kind, id) {
  const d = evState.map.data;
  if (!d) return null;
  if (kind === 'country' && d.level === 'planet') return d.countries.find((c) => c.id === id)?.n ?? 0;
  if (kind === 'region' && d.level === 'country') return d.items.filter((i) => i.region_id === id && pass(i)).length;
  return null;
}

// ---------------------------------------------------------------- panel
const safeUrl = (u) => (/^https?:\/\//i.test(u || '') ? u : null);
const utc = (iso) => (iso ? `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC` : '');

function ago(iso, t, lang) {
  if (!iso) return '';
  const min = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 60000));
  if (min < 60) return t('news.minAgo')(min);
  if (min < 48 * 60) return t('news.hAgo')(Math.round(min / 60));
  return new Date(iso).toLocaleDateString(lang === 'ru' ? 'ru-RU' : 'en-GB', { day: 'numeric', month: 'short' });
}

/** Localized place: the map's own name when the event is matched to it, else the provider's. */
function placeOf(it, ctx) {
  const map = (it.city_id && ctx.nameOf('city', it.city_id)) || (it.location_precision !== 'city' && it.region_id && ctx.nameOf('region', it.region_id));
  return map || (it.location_name || '').split(',')[0] || ctx.nameOf('country', it.country_id) || '';
}

export const eventTitle = (it, ctx) => `${ctx.t('ev.types')[it.event_type] || it.event_type} · ${placeOf(it, ctx)}`;

const badge = (it, ctx) => `<span class="ev-st st-${ctx.esc(it.status)}" title="${ctx.esc(ctx.t('ev.statusHint')[it.status] || '')}">${ctx.esc(ctx.t('ev.status')[it.status] || it.status)}</span>`;

export function eventRowHtml(it, ctx) {
  const { esc, t } = ctx;
  const n = it.n_independent;
  return `<li><button type="button" class="ev-row" data-ev-open="${esc(it.id)}">
    <i class="ev-dot cat-${esc(it.category)}${it.status === 'corroborated' ? ' solid' : ''}"></i>
    <span class="ev-t">${esc(eventTitle(it, ctx))}</span>
    <span class="ev-m">${badge(it, ctx)} · ${esc(t('ev.sources')(n))} · <time title="${esc(utc(it.last_seen_at))}">${esc(ago(it.last_seen_at, t, ctx.lang))}</time></span>
  </button></li>`;
}

/** ctx: { t, esc, fmt, lang, level, countryId, regionId, cityId, nameOf, hashFor, seg } */
export function eventsSectionHtml(ctx) {
  if (evState.detail) return eventCardHtml(ctx);
  const { t, esc, fmt } = ctx;
  const l = evState.list;
  const m = evState.map;
  const chips = CATEGORIES.map((c) => `<button type="button" class="chip cat-${c}${evState.cats.has(c) ? ' on' : ''}" data-ev-cat="${c}" aria-pressed="${evState.cats.has(c)}"><i></i>${esc(t('ev.cats')[c])}</button>`).join('');
  let body = '';
  if (l.status === 'error') {
    body = `<div class="note note-warn"><i></i><p>${esc(l.offline ? t('ev.offline') : t('ev.error'))}</p></div>
      <button class="btn" type="button" data-ev-retry>${esc(t('retry'))}</button>`;
  } else if (l.status === 'loading' || l.status === 'idle') {
    body = `<div class="news-skel ev-skel"><i></i><i></i><i></i></div>`;
  } else if (evState.focus) {
    const f = evState.focus;
    const items = (m.data?.items || []).filter((i) => f.ids.includes(i.id));
    body = `<div class="ev-focus"><span>${esc(f.label)} · ${fmt(items.length)} ${esc(t('ev.events')(items.length))}</span><button type="button" class="p-back" data-ev-unfocus>× ${esc(t('ev.all'))}</button></div>
      <ol class="ev-list">${items.map((it) => eventRowHtml(it, ctx)).join('')}</ol>`;
  } else {
    const fresh = l.meta?.window?.latest_data_at;
    body = `<p class="news-sum ev-sum"><b>${fmt(l.total)}</b> ${esc(t('ev.events')(l.total))} · ${esc(t('news.windowsLong')[ctx.hours])}${fresh ? ` · <span title="${esc(utc(fresh))}">${esc(t('news.updated'))} ${esc(ago(fresh, t, ctx.lang))}</span>` : ''}</p>`;
    body += topCountries(ctx) + coverageNote(ctx);
    body += l.items.length
      ? `<ol class="ev-list">${l.items.map((it) => eventRowHtml(it, ctx)).join('')}</ol>` +
        (l.more ? `<button class="btn btn-more" type="button" data-ev-more ${l.loadingMore ? 'disabled' : ''}>${esc(l.loadingMore ? t('loading') : t('news.more'))}</button>` : '')
      : `<p class="news-empty">${esc(t('ev.empty'))}</p>`;
  }
  return `
    <section class="news events" aria-live="polite">
      <div class="news-head"><h3>${esc(t('ev.title'))}</h3>${ctx.seg}</div>
      <div class="chips" role="group" aria-label="${esc(t('ev.filter'))}">${chips}</div>
      ${body}
      <p class="news-note">${esc(t('ev.note'))}</p>
    </section>`;
}

function topCountries(ctx) {
  const { esc, fmt, t } = ctx;
  const d = evState.map.data;
  if (ctx.level !== 'planet' || !d || d.level !== 'planet' || evState.map.status !== 'ready') return '';
  const rows = d.countries.slice(0, 8).map((c) => ({ label: ctx.nameOf('country', c.id), c }));
  if (!rows.length) return '';
  const max = rows[0].c.n || 1;
  return `<ul class="news-top ev-top">${rows.filter((r) => r.label).map(({ label, c }) => `<li><a href="${ctx.hashFor(c.id)}" title="${esc(t('ev.topHint')(c.conflict, c.corroborated))}"><span>${esc(label)}</span><b>${fmt(c.n)}</b><i style="width:${Math.max(4, (100 * c.n) / max).toFixed(0)}%"></i></a></li>`).join('')}</ul>`;
}

function coverageNote(ctx) {
  const d = evState.map.data;
  if (!d || d.level !== 'country' || d.country_id !== ctx.countryId || ctx.regionId) return '';
  const parts = [];
  if (d.country_only) parts.push(ctx.t('ev.countryOnly')(d.country_only));
  if (d.truncated) parts.push(ctx.t('ev.truncated')(d.items.length));
  return parts.length ? `<p class="news-cov">${ctx.esc(parts.join(' '))}</p>` : '';
}

function reason(e, t) {
  if (e.status === 'corroborated') return t('ev.reason.corroborated')(e.n_independent, e.n_articles, e.n_domains);
  if (e.status === 'reported') {
    if (!e.n_articles) return t('ev.reason.none');
    if (e.n_domains <= 1) return t('ev.reason.oneSite')(e.n_articles);
    return t('ev.reason.copies')(e.n_domains);
  }
  return e.status_reason;
}

function eventCardHtml(ctx) {
  const { t, esc, lang } = ctx;
  const d = evState.detail;
  const back = `<button type="button" class="p-back" data-ev-close>← ${esc(evState.focus ? evState.focus.label : t('ev.title'))}</button>`;
  if (d.status === 'loading') return `<section class="news events ev-card">${back}<div class="news-skel ev-skel"><i></i><i></i><i></i></div></section>`;
  if (d.status === 'error') {
    return `<section class="news events ev-card">${back}<div class="note note-warn"><i></i><p>${esc(d.offline ? t('ev.offline') : t('ev.errorOne'))}</p></div>
      <button class="btn" type="button" data-ev-open="${esc(d.id)}">${esc(t('retry'))}</button></section>`;
  }
  const e = d.event;
  const date = new Date(`${e.event_date}T00:00:00Z`).toLocaleDateString(lang === 'ru' ? 'ru-RU' : 'en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });
  const copies = e.n_domains > e.n_independent ? ` ${t('ev.copiesNote')(e.n_domains - e.n_independent)}` : '';
  const src = d.sources.items.map((s) => {
    const url = safeUrl(s.url);
    const title = esc(s.title || s.domain || url || '');
    const head = url ? `<a class="n-title" href="${esc(url)}" target="_blank" rel="noopener noreferrer nofollow">${title}</a>` : `<span class="n-title">${title}</span>`;
    const meta = [
      s.domain,
      t('ev.role')[s.role] || s.role,
      s.provider_confidence != null ? t('ev.confidence')(s.provider_confidence) : null,
      s.language,
    ].filter(Boolean).map(esc).join(' · ');
    const copy = s.copy_group ? ` · <span class="ev-copy" title="${esc(t('ev.copyHint'))}">${esc(t('ev.copy'))} ${esc(s.copy_group.slice(0, 4))}</span>` : '';
    const untitled = s.title ? '' : `<span class="n-place">${esc(t('ev.noTitle'))}</span>`;
    return `<li>${head}<span class="n-meta"><time title="${esc(t('news.seenHint'))} ${esc(utc(s.seen_at))}">${esc(ago(s.seen_at, t, lang))}</time> · ${meta}${copy}</span>${untitled}</li>`;
  }).join('');
  const more = d.sources.total > d.sources.items.length ? `<p class="news-cov">${esc(t('ev.moreSources')(d.sources.total - d.sources.items.length))}</p>` : '';
  const prec = t('ev.precision')[e.location_precision] || e.location_precision;
  return `
    <section class="news events ev-card" aria-live="polite">
      ${back}
      <div class="ev-tag"><i class="ev-dot cat-${esc(e.category)}${e.status === 'corroborated' ? ' solid' : ''}"></i>${esc(t('ev.cats')[e.category] || e.category)} ${badge(e, ctx)}</div>
      <h2 class="ev-h">${esc(eventTitle(e, ctx))}</h2>
      <dl class="kv ev-kv">
        <dt>${esc(t('ev.date'))}</dt><dd>${esc(date)}</dd>
        <dt>${esc(t('ev.place'))}</dt><dd>${esc(e.location_name || placeOf(e, ctx))} <span class="dim">· ${esc(prec)}</span></dd>
        ${e.actors?.length ? `<dt>${esc(t('ev.actors'))}</dt><dd>${esc(e.actors.join(', '))}</dd>` : ''}
        <dt>${esc(t('ev.seen'))}</dt><dd><span title="${esc(utc(e.first_seen_at))}">${esc(ago(e.first_seen_at, t, lang))}</span>${e.last_seen_at !== e.first_seen_at ? ` — <span title="${esc(utc(e.last_seen_at))}">${esc(ago(e.last_seen_at, t, lang))}</span>` : ''}</dd>
      </dl>
      <div class="note ev-reason st-${esc(e.status)}"><i></i><p>${esc(reason(e, t) + copies)}</p></div>
      <h3 class="ev-src-h">${esc(t('ev.sourcesTitle'))} <span class="count">${d.sources.total}</span></h3>
      ${src ? `<ol class="news-list ev-src">${src}</ol>` : `<p class="news-empty">${esc(t('ev.noSources'))}</p>`}
      ${more}
      <p class="news-note">${esc(t('ev.provenance')(e.provider_records, e.provider_event_codes.join(', ')))} ${esc(t('ev.note'))}</p>
    </section>`;
}
