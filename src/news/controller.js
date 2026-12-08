// Fetch policy for the news layer: requests only when the selected geography or the time
// window changes (never on pan/zoom), obsolete requests are aborted, stale responses ignored,
// recent results reused from a small cache, and the current view refreshed every few minutes.
import { getArticles, getCoverage } from '../api/news.js';
import { articlesKey, coverageKey, newsState, setHours } from './state.js';

const TTL_MS = 60_000;
const REFRESH_MS = 5 * 60_000;
const PAGE = 20;
const CACHE_MAX = 30;

export function createNewsController(onUpdate) {
  const cache = new Map(); // key → { t, data }
  const ctrl = { coverage: null, articles: null };

  const fromCache = (key) => {
    const hit = cache.get(key);
    return hit && Date.now() - hit.t < TTL_MS ? hit.data : null;
  };
  const toCache = (key, data) => {
    cache.delete(key);
    cache.set(key, { t: Date.now(), data });
    while (cache.size > CACHE_MAX) cache.delete(cache.keys().next().value);
  };

  async function load(kind, key, fetcher, apply, force) {
    const slot = newsState[kind];
    if (!force && slot.key === key && slot.status !== 'error') return;
    ctrl[kind]?.abort();
    slot.key = key;
    const hit = !force && fromCache(`${kind}:${key}`);
    if (hit) {
      apply(hit);
      slot.status = 'ready';
      onUpdate(kind);
      return;
    }
    const ac = (ctrl[kind] = new AbortController());
    slot.status = 'loading';
    onUpdate(kind);
    try {
      const data = await fetcher(ac.signal);
      if (ac.signal.aborted || slot.key !== key) return; // a newer selection won
      toCache(`${kind}:${key}`, data);
      apply(data);
      slot.status = 'ready';
      slot.offline = false;
    } catch (err) {
      if (ac.signal.aborted || slot.key !== key) return;
      slot.status = 'error';
      slot.offline = !!err.offline;
    }
    onUpdate(kind);
  }

  function refresh(force = false) {
    const geo = newsState.geo;
    const h = newsState.hours;
    load('coverage', coverageKey(geo, h), (signal) => getCoverage({ countryId: geo?.countryId, hours: h }, signal),
      (data) => { newsState.coverage.data = data; }, force);
    load('articles', articlesKey(geo, h), (signal) => getArticles({ ...geo, hours: h, limit: PAGE }, signal),
      (data) => Object.assign(newsState.articles, { items: data.items, total: data.total, more: data.items.length < data.total, meta: data.meta }), force);
  }

  async function loadMore() {
    const a = newsState.articles;
    if (a.status !== 'ready' || !a.more || a.loadingMore) return;
    const key = a.key;
    a.loadingMore = true;
    onUpdate('articles');
    try {
      const data = await getArticles({ ...newsState.geo, hours: newsState.hours, limit: PAGE, offset: a.items.length });
      if (a.key !== key) return;
      a.items = a.items.concat(data.items);
      a.more = a.items.length < data.total && data.items.length > 0 && a.items.length < 1000;
    } catch {
      // keep what is shown; the button stays available
    } finally {
      a.loadingMore = false;
      onUpdate('articles');
    }
  }

  setInterval(() => { if (!document.hidden && newsState.geo) refresh(true); }, REFRESH_MS);

  return {
    /** Called on every map render; only a changed geography triggers requests. */
    setGeo(geo) {
      if (!geo) return; // geography still loading: keep showing the previous results
      newsState.geo = geo;
      refresh();
    },
    setHours(h) {
      if (h === newsState.hours) return;
      setHours(h);
      refresh();
    },
    retry: () => newsState.geo && refresh(true),
    loadMore,
  };
}
