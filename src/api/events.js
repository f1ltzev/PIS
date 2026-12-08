import { apiGet } from './client.js';

const isArr = Array.isArray;
const hasMeta = (j) => j.meta && j.meta.window && typeof j.meta.window.hours === 'number';
const csv = (set) => (set && set.size ? [...set].sort().join(',') : undefined);

/** Map features: per country (no countryId) or drawable events of one country. */
export function getMapEvents({ countryId, hours }, signal) {
  return apiGet('/map/events', { country_id: countryId, hours }, {
    signal,
    check: (j) => hasMeta(j) && typeof j.total === 'number' && (countryId ? isArr(j.items) : isArr(j.countries)),
  });
}

/** Events of a place, most corroborated first. */
export function getEvents({ countryId, regionId, cityId, hours, categories, limit = 20, offset = 0 }, signal) {
  return apiGet('/events', { country_id: countryId, region_id: regionId, city_id: cityId, hours, category: csv(categories), limit, offset }, {
    signal,
    check: (j) => hasMeta(j) && typeof j.total === 'number' && isArr(j.items),
  });
}

const UUID = /^[0-9a-f-]{36}$/i;

export function getEvent(id, signal) {
  if (!UUID.test(id)) return Promise.reject(new Error('bad id'));
  return apiGet(`/events/${id}`, null, { signal, check: (j) => j.id === id && typeof j.status === 'string' });
}

export function getEventSources(id, signal) {
  if (!UUID.test(id)) return Promise.reject(new Error('bad id'));
  return apiGet(`/events/${id}/sources`, { limit: 50 }, { signal, check: (j) => isArr(j.items) && typeof j.total === 'number' });
}
