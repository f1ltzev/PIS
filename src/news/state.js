// News layer state: filters and the latest results. Separate from the map's geographic cache.

export const WINDOWS = [1, 24, 168]; // hours

const saved = Number(localStorage.getItem('pis-news-hours'));

export const newsState = {
  hours: WINDOWS.includes(saved) ? saved : 24,
  geo: null, // { countryId, regionId, cityId }
  // status: idle | loading | ready | error ; offline: backend not reachable
  coverage: { status: 'idle', key: null, data: null, offline: false },
  articles: { status: 'idle', key: null, items: [], total: 0, more: false, loadingMore: false, offline: false, meta: null },
};

export function setHours(h) {
  newsState.hours = h;
  localStorage.setItem('pis-news-hours', String(h));
}

/** Coverage is per planet or per country; region and city views reuse the country's. */
export const coverageKey = (geo, hours) => `${geo?.countryId || '*'}|${hours}`;
export const articlesKey = (geo, hours) => `${geo?.countryId || '*'}|${geo?.regionId || ''}|${geo?.cityId || ''}|${hours}`;
