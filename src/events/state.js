// Event layer state: filters, the latest results and the open event. Separate from the map's
// geographic cache and from the news layer (the time window is shared with news).

export const CATEGORIES = ['conflict', 'protest', 'coercion', 'tension', 'aid'];

const savedTab = localStorage.getItem('pis-data-tab');
let savedCats = [];
try { savedCats = JSON.parse(localStorage.getItem('pis-event-cats') || '[]').filter((c) => CATEGORIES.includes(c)); } catch { /* ignore */ }

export const evState = {
  tab: ['news', 'hazards'].includes(savedTab) ? savedTab : 'events', // panel tab: events | news | hazards
  cats: new Set(savedCats), // active category filter; empty = all
  geo: null,
  // status: idle | loading | ready | error ; offline: backend not reachable
  map: { status: 'idle', key: null, data: null, offline: false },
  list: { status: 'idle', key: null, items: [], total: 0, more: false, loadingMore: false, offline: false, meta: null },
  focus: null, // { key, label, ids } marker group selected on the map
  detail: null, // { id, status, event, sources, offline }
};

export function setTab(tab) {
  evState.tab = tab;
  localStorage.setItem('pis-data-tab', tab);
}

export function toggleCat(cat) {
  if (!CATEGORIES.includes(cat)) return;
  if (evState.cats.has(cat)) evState.cats.delete(cat); else evState.cats.add(cat);
  localStorage.setItem('pis-event-cats', JSON.stringify([...evState.cats]));
}

/** Map features are per planet or per country (region and city views filter the country's). */
export const mapKey = (geo, hours) => `${geo?.countryId || '*'}|${hours}`;
export const listKey = (geo, hours, cats) => `${geo?.countryId || '*'}|${geo?.regionId || ''}|${geo?.cityId || ''}|${hours}|${[...cats].sort().join(',')}`;
