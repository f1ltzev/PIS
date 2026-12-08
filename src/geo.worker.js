// Geometry worker: fetches, parses and projects geodata off the main thread, so the
// map keeps animating while a country loads. Replies with strings, numbers and typed arrays.
import { processWorld, processCountry, processRegion, transferables } from './geo.js';

self.onmessage = async ({ data: { id, kind, url } }) => {
  try {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`${res.status} ${url}`);
    const json = await res.json();
    const process = { world: processWorld, country: processCountry, region: processRegion }[kind];
    const result = process ? process(json) : json;
    self.postMessage({ id, result }, transferables(result));
  } catch (err) {
    self.postMessage({ id, error: String(err?.message || err) });
  }
};
