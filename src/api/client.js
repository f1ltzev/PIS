// Minimal HTTP client for the PIS backend: same-origin /api/v1 (proxied by Vite), timeouts,
// cancellation and response-shape checks. Returns plain objects; never touches the DOM.

const API = '/api/v1';
const TIMEOUT_MS = 12000;

export class ApiError extends Error {
  constructor(message, { status = 0, offline = false } = {}) {
    super(message);
    this.status = status;
    this.offline = offline; // backend not reachable (network error, proxy 5xx, timeout)
  }
}

/**
 * GET a JSON resource. `signal` cancels it (an aborted request rejects with AbortError).
 * `check(json)` must return true for the expected shape.
 */
export async function apiGet(path, params, { signal, check } = {}) {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) if (v != null && v !== '') qs.set(k, v);
  return request(`${path}${qs.size ? `?${qs}` : ''}`, { headers: { Accept: 'application/json' } }, { signal, check });
}

/** POST a JSON body, same guarantees as apiGet. */
export function apiPost(path, body, { signal, check } = {}) {
  return request(path, { method: 'POST', headers: { Accept: 'application/json', 'Content-Type': 'application/json' }, body: JSON.stringify(body) }, { signal, check });
}

async function request(path, init, { signal, check } = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(new DOMException('timeout', 'TimeoutError')), TIMEOUT_MS);
  const onAbort = () => ctrl.abort(signal.reason);
  signal?.addEventListener('abort', onAbort, { once: true });
  try {
    let res;
    try {
      res = await fetch(`${API}${path}`, { ...init, signal: ctrl.signal });
    } catch (err) {
      if (signal?.aborted) throw err;
      throw new ApiError('backend unreachable', { offline: true });
    }
    // The dev proxy answers 502/504 when the backend is not running.
    if (res.status >= 500) throw new ApiError(`HTTP ${res.status}`, { status: res.status, offline: res.status === 502 || res.status === 504 });
    if (!res.ok) throw new ApiError(`HTTP ${res.status}`, { status: res.status });
    const json = await res.json().catch(() => null);
    if (!json || (check && !check(json))) throw new ApiError('unexpected response');
    return json;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', onAbort);
  }
}
