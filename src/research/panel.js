// Research query in the panel (plan, phases 6-7): a short query for the selected geography and
// time window, answered with stored evidence (events and article links) and the backend's list
// of limitations. An AI summary of that evidence is generated only when the user asks for it;
// its citations [A1]/[E1] link back to the listed records. A new submit aborts the previous one.
import { research } from '../api/research.js';
import { eventRowHtml } from '../events/render.js';

export const rsState = { status: 'idle', query: '', data: null, offline: false, key: null, req: null, ai: 'idle' };
let ctrl = null;

const TIME_RANGE = { 1: 'last_24_hours', 24: 'last_24_hours', 168: 'last_7_days' };

/** geo: { countryId, regionId, cityId } ; hours: the panel's window. */
export async function runResearch(query, geo, hours, lang, onUpdate) {
  query = query.trim();
  if (query.length < 2) return;
  ctrl?.abort();
  const ac = (ctrl = new AbortController());
  const geography = geo?.cityId ? { type: 'city', id: geo.cityId, country_id: geo.countryId }
    : geo?.regionId ? { type: 'region', id: geo.regionId, country_id: geo.countryId }
    : geo?.countryId ? { type: 'country', id: geo.countryId } : { type: 'planet' };
  const key = JSON.stringify([query, geography, hours]);
  const req = { query, geography, timeRange: TIME_RANGE[hours] || 'last_7_days', language: lang };
  Object.assign(rsState, { status: 'loading', query, key, offline: false, req, ai: 'idle' });
  onUpdate();
  try {
    const data = await research(req, ac.signal);
    if (ac.signal.aborted || rsState.key !== key) return;
    Object.assign(rsState, { status: 'ready', data });
  } catch (err) {
    if (ac.signal.aborted || rsState.key !== key) return;
    Object.assign(rsState, { status: 'error', offline: !!err.offline });
  }
  onUpdate();
}

/** Same query again with synthesize: true; the evidence comes back with the answer. */
export async function runSynthesis(onUpdate) {
  if (rsState.status !== 'ready' || rsState.ai === 'loading' || !rsState.req) return;
  ctrl?.abort();
  const ac = (ctrl = new AbortController());
  const key = rsState.key;
  rsState.ai = 'loading';
  onUpdate();
  try {
    const data = await research({ ...rsState.req, synthesize: true }, ac.signal);
    if (ac.signal.aborted || rsState.key !== key) return;
    Object.assign(rsState, { data, ai: 'ready' });
  } catch (err) {
    if (ac.signal.aborted || rsState.key !== key) return;
    Object.assign(rsState, { ai: 'error', offline: !!err.offline });
  }
  onUpdate();
}

export function clearResearch() {
  ctrl?.abort();
  Object.assign(rsState, { status: 'idle', data: null, key: null, req: null, ai: 'idle' });
}

export const researchActive = () => rsState.status !== 'idle';

export function researchFormHtml(ctx) {
  const { t, esc } = ctx;
  return `<form class="rs-form" data-rs-form role="search">
    <input name="q" type="search" maxlength="200" autocomplete="off" value="${esc(rsState.query)}" placeholder="${esc(t('rs.placeholder'))}" aria-label="${esc(t('rs.label'))}" />
    <button class="btn" type="submit">${esc(t('rs.go'))}</button>
  </form>`;
}

function limitText(x, d, t) {
  const f = t('rs.lim')[x.code];
  if (typeof f === 'function') return f(d.coverage.data_from ? `${d.coverage.data_from.slice(0, 16).replace('T', ' ')} UTC` : '');
  return f || x.message;
}

const safeUrl = (u) => (/^https?:\/\//i.test(u || '') ? u : null);
const MAX_LABELLED = 12; // matches the server's evidence bound (app/services/synthesis.py)

function citeHtml(label, d, esc) {
  const i = Number(label.slice(1)) - 1;
  if (label[0] === 'A') {
    const a = d.evidence.articles[i];
    const url = a && safeUrl(a.url);
    return url ? `<a class="rs-cite" href="${esc(url)}" target="_blank" rel="noopener noreferrer nofollow" title="${esc(a.title || a.domain || '')}">${esc(label)}</a>` : `<span class="rs-cite">${esc(label)}</span>`;
  }
  const e = d.evidence.events[i];
  return e ? `<button type="button" class="rs-cite ev" data-ev-open="${esc(e.id)}" title="${esc(e.title)}">${esc(label)}</button>` : `<span class="rs-cite">${esc(label)}</span>`;
}

/** Escape model text, then turn [A1]/[E1] into links to the cited records. */
const withCites = (text, d, esc) => esc(text).replace(/\[([AE]\d{1,2})\]/g, (_, l) => citeHtml(l, d, esc));

function aiHtml(ctx) {
  const { t, esc } = ctx;
  const d = rsState.data;
  const ai = t('rs.ai');
  const empty = !d.evidence.articles.length && !d.evidence.events.length;
  if (rsState.ai === 'loading') return `<div class="rs-ai loading" aria-busy="true"><p class="rs-ai-wait">${esc(ai.loading)}</p><div class="news-skel ev-skel"><i></i><i></i></div></div>`;
  if (rsState.ai === 'error') {
    return `<div class="note note-warn"><i></i><p>${esc(rsState.offline ? t('ev.offline') : ai.error)} <button type="button" class="link" data-rs-ai>${esc(ai.retry)}</button></p></div>`;
  }
  const st = d.answer_status;
  if (st === 'not_requested') {
    if (empty) return '';
    return `<div class="rs-ai-cta"><button type="button" class="btn" data-rs-ai>${esc(ai.btn)}</button><p>${esc(ai.hint)}</p></div>`;
  }
  if (st !== 'generated' && st !== 'partial') return `<div class="note note-info"><i></i><p>${esc(ai.status[st] || ai.error)}</p></div>`;
  const s = d.synthesis || {};
  const findings = d.findings.map((f) => `<li>${esc(f.text)} ${f.sources.map((x) => citeHtml(x.label, d, esc)).join('')}</li>`).join('');
  return `<div class="rs-ai">
    <h3>${esc(ai.title)}</h3>
    ${d.answer ? `<p class="rs-answer">${withCites(d.answer, d, esc)}</p>` : ''}
    ${findings ? `<ul class="rs-findings">${findings}</ul>` : ''}
    ${d.uncertainty ? `<p class="rs-unc"><b>${esc(ai.uncertainty)}:</b> ${esc(d.uncertainty)}</p>` : ''}
    ${d.missing ? `<p class="rs-unc"><b>${esc(ai.missing)}:</b> ${esc(d.missing)}</p>` : ''}
    <p class="rs-ai-meta">${esc(ai.disclaimer)} · ${esc(s.model || '')}${s.cached ? ` · ${esc(ai.cached)}` : ''}</p>
  </div>`;
}

export function researchResultsHtml(ctx) {
  const { t, esc, fmt } = ctx;
  const close = `<button type="button" class="p-back" data-rs-close>× ${esc(t('rs.close'))}</button>`;
  if (rsState.status === 'loading') return `<section class="news rs">${close}<div class="news-skel ev-skel"><i></i><i></i><i></i></div></section>`;
  if (rsState.status === 'error') {
    return `<section class="news rs">${close}<div class="note note-warn"><i></i><p>${esc(rsState.offline ? t('ev.offline') : t('rs.error'))}</p></div></section>`;
  }
  const d = rsState.data;
  const ev = d.evidence;
  const parsed = [...d.parsed.categories.map((c) => t('ev.cats')[c]), ...d.parsed.terms.map((w) => `«${w}»`)];
  const lbl = (p, i) => (i < MAX_LABELLED ? `<span class="rs-lbl">${p}${i + 1}</span>` : '');
  const arts = ev.articles.map((a, i) => {
    const url = safeUrl(a.url);
    const title = esc(a.title || a.domain || url || '');
    const head = url ? `<a class="n-title" href="${esc(url)}" target="_blank" rel="noopener noreferrer nofollow">${title}</a>` : `<span class="n-title">${title}</span>`;
    const meta = [a.domain, a.language, a.copies ? t('news.copies')(a.copies) : null, a.seen_at ? `${a.seen_at.slice(0, 16).replace('T', ' ')} UTC` : null].filter(Boolean).map(esc).join(' · ');
    return `<li>${lbl('A', i)}${head}<span class="n-meta">${meta}</span></li>`;
  }).join('');
  return `
    <section class="news rs" aria-live="polite">
      <div class="rs-head">${close}<span class="rs-scope">${esc(ctx.scope)} · ${esc(t('rs.ranges')[d.time_range] || d.time_range)}</span></div>
      <p class="rs-parsed">${esc(t('rs.parsed'))}: ${parsed.length ? esc(parsed.join(', ')) : esc(t('rs.nothingParsed'))}</p>
      ${aiHtml(ctx)}
      <h3>${esc(t('ev.title'))} <span class="count">${fmt(ev.events_total)}</span></h3>
      ${ev.events.length ? `<ol class="ev-list">${ev.events.map((e, i) => eventRowHtml(e, ctx).replace('<li>', `<li class="rs-ev">${lbl('E', i)}`)).join('')}</ol>` : `<p class="news-empty">${esc(t('rs.noEvents'))}</p>`}
      <h3 class="rs-h">${esc(t('rs.articles'))} <span class="count">${fmt(ev.articles_total)}</span></h3>
      ${arts ? `<ol class="news-list">${arts}</ol>` : `<p class="news-empty">${esc(t('rs.noArticles'))}</p>`}
      ${ev.articles_total > ev.articles.length ? `<p class="news-cov">${esc(t('rs.shown')(ev.articles.length, ev.articles_total))}</p>` : ''}
      <details class="rs-lim"><summary>${esc(t('rs.limitations'))} (${d.limitations.length})</summary><ul>${d.limitations.map((x) => `<li>${esc(limitText(x, d, t))}</li>`).join('')}</ul></details>
    </section>`;
}
