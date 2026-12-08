import { apiGet } from './client.js';

const UUID = /^[0-9a-f-]{36}$/i;

/** Hazard points from official feeds (USGS, GDACS, EONET) active in the window, most severe first. */
export function getMapHazards({ hours }, signal) {
  return apiGet('/map/hazards', { hours }, { signal, check: (j) => Array.isArray(j.items) && j.meta });
}

export function getHazard(id, signal) {
  if (!UUID.test(id)) return Promise.reject(new Error('bad id'));
  return apiGet(`/hazards/${id}`, null, { signal, check: (j) => j.id === id });
}
