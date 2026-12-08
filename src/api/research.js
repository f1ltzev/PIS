import { apiPost } from './client.js';

/** Research query for the current geography; `synthesize` asks the server for an AI summary
 *  of the retrieved evidence (opt-in, one model call at most, cached server-side). */
export function research({ query, geography, timeRange, language, synthesize = false }, signal) {
  return apiPost('/research/query', { query, geography, time_range: timeRange, language, limit: 10, synthesize }, {
    signal,
    check: (j) => j.evidence && Array.isArray(j.evidence.articles) && Array.isArray(j.evidence.events) && Array.isArray(j.limitations),
  });
}
