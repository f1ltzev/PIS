import { apiGet } from './client.js';

const isArr = Array.isArray;
const hasMeta = (j) => j.meta && j.meta.window && typeof j.meta.window.hours === 'number';

/** Mention counts: per country (no countryId) or per region + city points of one country. */
export function getCoverage({ countryId, hours }, signal) {
  return apiGet('/map/coverage', { country_id: countryId, hours }, {
    signal,
    check: (j) => hasMeta(j) && typeof j.total === 'number' && (countryId ? isArr(j.regions) && isArr(j.points) : isArr(j.countries)),
  });
}

/** Latest articles mentioning a place (metadata only). */
export function getArticles({ countryId, regionId, cityId, hours, limit = 20, offset = 0 }, signal) {
  return apiGet('/articles', { country_id: countryId, region_id: regionId, city_id: cityId, hours, limit, offset }, {
    signal,
    check: (j) => hasMeta(j) && typeof j.total === 'number' && isArr(j.items),
  });
}
