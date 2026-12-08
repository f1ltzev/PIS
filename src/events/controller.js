// Fetch policy for the event layer, same as the news layer: requests only when the selected
// geography, the time window or the category filter changes (never on pan/zoom), obsolete
// requests aborted, stale responses ignored, results reused for a minute, the current view
// refreshed every few minutes. The event card loads its details and sources on open only.
import { getEvent, getEventSources, getEvents, getMapEvents } from '../api/events.js';
import { evState, listKey, mapKey, toggleCat } from './state.js';

const TTL_MS = 60_000;
const REFRESH_MS = 5 * 60_000;
const PAGE = 20;
const CACHE_MAX = 30;

export function createEventsController(onUpdate) {
  const cache = new Map();
  const ctrl = { map: null, list: null, detail: null };
  let hours = 24;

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
    const slot = evState[kind];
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
      if (ac.signal.aborted || slot.key !== key) return;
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
    const geo = evState.geo;
    load('map', mapKey(geo, hours), (signal) => getMapEvents({ countryId: geo?.countryId, hours }, signal),
      (data) => { evState.map.data = data; }, force);
    load('list', listKey(geo, hours, evState.cats), (signal) => getEvents({ ...geo, hours, categories: evState.cats, limit: PAGE }, signal),
      (data) => Object.assign(evState.list, { items: data.items, total: data.total, more: data.items.length < data.total, meta: data.meta }), force);
  }

  async function loadMore() {
    const l = evState.list;
    if (l.status !== 'ready' || !l.more || l.loadingMore) return;
    const key = l.key;
    l.loadingMore = true;
    onUpdate('list');
    try {
      const data = await getEvents({ ...evState.geo, hours, categories: evState.cats, limit: PAGE, offset: l.items.length });
      if (l.key !== key) return;
      l.items = l.items.concat(data.items);
      l.more = l.items.length < data.total && data.items.length > 0 && l.items.length < 1000;
    } catch {
      // keep what is shown
    } finally {
      l.loadingMore = false;
      onUpdate('list');
    }
  }

  async function open(id) {
    ctrl.detail?.abort();
    const ac = (ctrl.detail = new AbortController());
    evState.detail = { id, status: 'loading', event: null, sources: null, offline: false };
    onUpdate('detail');
    try {
      const [event, sources] = await Promise.all([getEvent(id, ac.signal), getEventSources(id, ac.signal)]);
      if (ac.signal.aborted || evState.detail?.id !== id) return;
      Object.assign(evState.detail, { status: 'ready', event, sources });
    } catch (err) {
      if (ac.signal.aborted || evState.detail?.id !== id) return;
      Object.assign(evState.detail, { status: 'error', offline: !!err.offline });
    }
    onUpdate('detail');
  }

  function close() {
    ctrl.detail?.abort();
    evState.detail = null;
    onUpdate('detail');
  }

  setInterval(() => { if (!document.hidden && evState.geo) refresh(true); }, REFRESH_MS);

  return {
    /** Called on every map render; only a changed geography or window triggers requests. */
    setGeo(geo, h) {
      if (!geo) return;
      const moved = !evState.geo || geo.countryId !== evState.geo.countryId || geo.regionId !== evState.geo.regionId || geo.cityId !== evState.geo.cityId;
      if (moved) {
        evState.focus = null;
        if (evState.detail) close();
      }
      evState.geo = geo;
      hours = h;
      refresh();
    },
    toggleCat(cat) {
      toggleCat(cat);
      evState.focus = null;
      refresh();
      onUpdate('map');
    },
    focus(group) {
      evState.focus = group;
      if (evState.detail) close();
      onUpdate('focus');
    },
    retry: () => evState.geo && refresh(true),
    loadMore,
    open,
    close,
  };
}
