// Drawing for the news layer: markers in the reserved SVG group `layer-data` (keyed joins,
// bounded counts, nothing else on the map is touched) and the panel's news section (HTML).
import { projection } from '../geo.js';
import { WINDOWS, newsState } from './state.js';

const MAX_R = 13; // px on screen, largest aggregate
const MIN_R = 3;
const PLANET_MAX = 60;

/**
 * ctx: { level, countryId, regionId, cityId, worldById, regionById }
 * Planet: one aggregate ring per country, at its label point (a symbol, not a location).
 * Country/region/city: one ring per region at its label point, plus city-level mention points.
 */
export function renderNewsLayer(g, ctx) {
  const cov = newsState.coverage;
  const data = cov.status === 'ready' || (cov.status === 'loading' && cov.data) ? cov.data : null;
  let rings = [], dots = [];
  if (data) {
    const planet = data.level === 'planet';
    if (planet && ctx.level === 'planet') {
      // The most mentioned countries only: a ring per country with one or two articles is noise
      // at planet scale. Every country's exact count is in its tooltip and the panel.
      const top = data.countries.slice(0, PLANET_MAX);
      const max = Math.max(1, ...top.map((c) => c.n));
      for (const c of top) {
        const f = ctx.worldById.get(c.id);
        if (f?.lp) rings.push({ id: `c:${c.id}`, p: f.lp, r: radius(c.n, max), n: c.n });
      }
    } else if (!planet && data.country_id === ctx.countryId && ctx.regionById) {
      const max = Math.max(1, ...data.regions.map((r) => r.n));
      for (const r of data.regions) {
        if (r.id === ctx.regionId) continue; // the selected region shows its points instead
        const reg = ctx.regionById.get(r.id);
        if (reg?.lp) rings.push({ id: `r:${r.id}`, p: reg.lp, r: radius(r.n, max), n: r.n });
      }
      const pts = ctx.regionId ? data.points.filter((p) => p.region_id === ctx.regionId) : data.points;
      const pmax = Math.max(1, ...pts.map((p) => p.n));
      for (const p of pts) {
        const xy = projection([p.lon, p.lat]);
        if (xy) dots.push({ id: `p:${p.city_id || p.name}`, p: xy, r: 2 + 3 * Math.sqrt(p.n / pmax), n: p.n, matched: p.matched, sel: !!ctx.cityId && p.city_id === ctx.cityId });
      }
    }
  }
  g.classed('stale', cov.status === 'loading');
  g.selectAll('circle.nr')
    .data(rings, (d) => d.id)
    .join((e) => e.append('circle').attr('class', 'nr'))
    .attr('cx', (d) => d.p[0])
    .attr('cy', (d) => d.p[1])
    .style('--r', (d) => `${d.r.toFixed(1)}px`);
  g.selectAll('circle.nd')
    .data(dots, (d) => d.id)
    .join((e) => e.append('circle').attr('class', 'nd'))
    .classed('unmatched', (d) => !d.matched)
    .classed('sel', (d) => d.sel)
    .attr('cx', (d) => d.p[0])
    .attr('cy', (d) => d.p[1])
    .style('--r', (d) => `${d.r.toFixed(1)}px`);
}

const radius = (n, max) => MIN_R + (MAX_R - MIN_R) * Math.sqrt(n / max);

/** Count of articles mentioning a country/region in the current window, for tooltips. */
export function newsCount(kind, id) {
  const d = newsState.coverage.data;
  if (!d) return null;
  if (kind === 'country' && d.level === 'planet') return d.countries.find((c) => c.id === id)?.n ?? 0;
  if (kind === 'region' && d.level === 'country') return d.regions.find((r) => r.id === id)?.n ?? 0;
  return null;
}

// ---------------------------------------------------------------- panel section
const safeUrl = (u) => (/^https?:\/\//i.test(u || '') ? u : null);

function ago(iso, t, lang) {
  if (!iso) return '';
  const min = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 60000));
  if (min < 60) return t('news.minAgo')(min);
  if (min < 48 * 60) return t('news.hAgo')(Math.round(min / 60));
  return new Date(iso).toLocaleDateString(lang === 'ru' ? 'ru-RU' : 'en-GB', { day: 'numeric', month: 'short' });
}
const utc = (iso) => (iso ? `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC` : '');

/** ctx: { t, esc, fmt, lang, level, countryId, regionId, cityId, nameOf(kind,id) , hashFor } */
export function newsSectionHtml(ctx) {
  const { t, esc, fmt } = ctx;
  const a = newsState.articles;
  const cov = newsState.coverage;
  const seg = WINDOWS.map((h) => `<button type="button" data-news-hours="${h}" class="${h === newsState.hours ? 'on' : ''}">${esc(t('news.windows')[h])}</button>`).join('');
  let body = '';

  if (a.status === 'error' || (a.status === 'idle' && cov.status === 'error')) {
    body = `<div class="note note-warn"><i></i><p>${esc(a.offline ? t('news.offline') : t('news.error'))}</p></div>
      <button class="btn" type="button" data-news-retry>${esc(t('retry'))}</button>`;
  } else if (a.status === 'loading' || a.status === 'idle') {
    body = `<div class="news-skel"><i></i><i></i><i></i></div>`;
  } else {
    const meta = a.meta?.window;
    const fresh = meta?.latest_data_at ? `${t('news.updated')} ${ago(meta.latest_data_at, t, ctx.lang)}` : '';
    body = `<p class="news-sum"><b>${fmt(a.total)}</b> ${esc(t('news.articles')(a.total))} · ${esc(t('news.windowsLong')[newsState.hours])}${fresh ? ` · <span title="${esc(utc(meta.latest_data_at))}">${esc(fresh)}</span>` : ''}</p>`;
    body += topPlaces(ctx);
    if (!a.items.length) {
      body += `<p class="news-empty">${esc(t('news.empty'))}</p>`;
    } else {
      body += `<ol class="news-list">${a.items.map((it) => item(it, ctx)).join('')}</ol>`;
      if (a.more) body += `<button class="btn btn-more" type="button" data-news-more ${a.loadingMore ? 'disabled' : ''}>${esc(a.loadingMore ? t('loading') : t('news.more'))}</button>`;
    }
  }
  return `
    <section class="news" aria-live="polite">
      <div class="news-head"><h3>${esc(t('news.title'))}</h3><div class="seg" role="group" aria-label="${esc(t('news.window'))}">${seg}</div></div>
      ${body}
      <p class="news-note">${esc(t('news.note'))}</p>
    </section>`;
}

function item(it, ctx) {
  const { t, esc } = ctx;
  const url = safeUrl(it.url);
  const title = esc(it.title || it.domain || t('news.untitled'));
  const meta = [it.domain, it.language, it.copies ? t('news.copies')(it.copies) : null].filter(Boolean).map(esc).join(' · ');
  const places = it.places?.length ? `<span class="n-place" title="${esc(t('news.placesHint'))}"><i class="pr pr-${esc(it.precision)}"></i>${esc(it.places.join(' · '))}</span>` : '';
  const when = `<time datetime="${esc(it.seen_at || '')}" title="${esc(t('news.seenHint'))} ${esc(utc(it.seen_at))}">${esc(ago(it.seen_at, t, ctx.lang))}</time>`;
  const head = url ? `<a class="n-title" href="${esc(url)}" target="_blank" rel="noopener noreferrer nofollow">${title}</a>` : `<span class="n-title">${title}</span>`;
  return `<li>${head}<span class="n-meta">${when} · ${meta}</span>${places}</li>`;
}

function topPlaces(ctx) {
  const { t, esc, fmt } = ctx;
  const d = newsState.coverage.data;
  if (!d || newsState.coverage.status !== 'ready' || ctx.cityId) return '';
  let rows = [];
  if (d.level === 'planet' && ctx.level === 'planet') {
    rows = d.countries.slice(0, 8).map((c) => ({ label: ctx.nameOf('country', c.id), n: c.n, href: ctx.hashFor(c.id) }));
  } else if (d.level === 'country' && d.country_id === ctx.countryId && !ctx.regionId) {
    rows = d.regions.slice(0, 6).map((r) => ({ label: ctx.nameOf('region', r.id), n: r.n, href: ctx.hashFor(ctx.countryId, r.id) }));
  } else if (d.level === 'country' && ctx.regionId) {
    rows = d.points.filter((p) => p.region_id === ctx.regionId && p.city_id).slice(0, 6)
      .map((p) => ({ label: ctx.nameOf('city', p.city_id) || p.name, n: p.n, href: ctx.hashFor(ctx.countryId, ctx.regionId, p.city_id) }));
  }
  rows = rows.filter((r) => r.label);
  if (!rows.length) return '';
  const max = rows[0].n || 1;
  return `<ul class="news-top">${rows.map((r) => `<li><a href="${r.href}"><span>${esc(r.label)}</span><b>${fmt(r.n)}</b><i style="width:${Math.max(4, (100 * r.n) / max).toFixed(0)}%"></i></a></li>`).join('')}</ul>
    ${d.level === 'country' && !ctx.regionId && d.country_only ? `<p class="news-cov">${esc(t('news.countryOnly')(d.country_only))}</p>` : ''}`;
}
