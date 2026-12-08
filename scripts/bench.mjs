// Performance benchmark for the PIS map.
// Usage: npm run build && node scripts/bench.mjs <label> [runs]   (env BLOCK=<regex> aborts matching requests)
// Serves dist/ with `vite preview`, drives headless Edge through the scenarios from the
// optimisation brief, and records frame timing, CPU time (renderer + GPU process),
// main-thread work breakdown from a DevTools trace, memory and load time.
import { chromium } from 'playwright-core';
import { spawn } from 'node:child_process';
import fs from 'node:fs';

const LABEL = process.argv[2] || 'run';
const RUNS = +(process.argv[3] || 2);
const PORT = 4179;
const URL = `http://localhost:${PORT}/`;
const VIEW = { width: 1440, height: 900 };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const BROWSER = ['C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', 'C:/Program Files/Google/Chrome/Application/chrome.exe'].find((p) => fs.existsSync(p));

async function startServer() {
  const proc = spawn(process.execPath, ['node_modules/vite/bin/vite.js', 'preview', '--port', String(PORT), '--strictPort'], { stdio: 'pipe' });
  for (let i = 0; i < 100; i++) {
    try { if ((await fetch(URL)).ok) return proc; } catch {}
    await sleep(200);
  }
  throw new Error('preview server did not start');
}

// In-page frame recorder (rAF timestamps).
const RECORDER = `window.__frames = []; (function loop(t){ window.__frames.push(t); window.__rafId = requestAnimationFrame(loop); })(performance.now());`;
function frameStats(ts) {
  const d = [];
  for (let i = 1; i < ts.length; i++) d.push(ts[i] - ts[i - 1]);
  if (!d.length) return { fps: 0, p95: 0, long: 0 };
  const sorted = [...d].sort((a, b) => a - b);
  const total = ts[ts.length - 1] - ts[0];
  return {
    fps: +(d.length / (total / 1000)).toFixed(1),
    p95: +sorted[Math.floor(sorted.length * 0.95)].toFixed(1),
    worst: +sorted[sorted.length - 1].toFixed(1),
    long: d.filter((x) => x > 33.4).length, // frames that missed two vsyncs
  };
}

const TRACE_CATS = ['devtools.timeline', 'disabled-by-default-devtools.timeline', 'blink', 'cc', 'v8.execute', ...(process.env.TOP ? ['viz', 'gpu', 'skia'] : [])];
const BUCKETS = {
  script: ['FunctionCall', 'EventDispatch', 'TimerFire', 'FireAnimationFrame', 'EvaluateScript', 'v8.compile'],
  style: ['UpdateLayoutTree', 'RecalculateStyles'],
  layout: ['Layout'],
  paint: ['Paint', 'PrePaint', 'Layerize', 'UpdateLayer'],
  raster: ['RasterTask'],
};
function traceBreakdown(buf) {
  const json = JSON.parse(buf.toString());
  const events = json.traceEvents || json;
  const out = Object.fromEntries(Object.keys(BUCKETS).map((k) => [k, 0]));
  // Count only top-level occurrences per thread to avoid double counting nested events.
  const byThread = new Map();
  for (const e of events) {
    if (e.ph !== 'X' || !e.dur) continue;
    const bucket = Object.keys(BUCKETS).find((k) => BUCKETS[k].includes(e.name));
    if (!bucket) continue;
    const key = `${e.pid}:${e.tid}:${bucket}`;
    if (!byThread.has(key)) byThread.set(key, []);
    byThread.get(key).push(e);
  }
  for (const [key, list] of byThread) {
    const bucket = key.split(':')[2];
    list.sort((a, b) => a.ts - b.ts);
    let end = -1;
    for (const e of list) {
      if (e.ts >= end) { out[bucket] += e.dur; end = e.ts + e.dur; }
    }
  }
  for (const k in out) out[k] = Math.round(out[k] / 1000);
  if (process.env.TOP) {
    const tot = {};
    for (const e of events) if (e.ph === 'X' && e.dur) tot[e.name] = (tot[e.name] || 0) + e.dur;
    out.top = Object.entries(tot).sort((a, b) => b[1] - a[1]).slice(0, 10).map(([n, d]) => `${n}:${Math.round(d / 1000)}`).join(' ');
  }
  return out;
}

async function procCpu(bcdp) {
  const { processInfo } = await bcdp.send('SystemInfo.getProcessInfo');
  const sum = { renderer: 0, gpu: 0 };
  for (const p of processInfo) if (p.type in sum) sum[p.type] += p.cpuTime;
  return sum;
}
async function metrics(cdp) {
  const { metrics } = await cdp.send('Performance.getMetrics');
  return Object.fromEntries(metrics.map((m) => [m.name, m.value]));
}

async function measure(ctx, name, fn) {
  const { browser, page, cdp, bcdp } = ctx;
  await page.evaluate(RECORDER);
  const cpu0 = await procCpu(bcdp);
  const m0 = await metrics(cdp);
  await browser.startTracing(page, { categories: TRACE_CATS });
  const t0 = Date.now();
  const extra = (await fn()) || {};
  const wall = Date.now() - t0;
  const trace = await browser.stopTracing();
  const m1 = await metrics(cdp);
  const cpu1 = await procCpu(bcdp);
  const frames = await page.evaluate(() => { cancelAnimationFrame(window.__rafId); return window.__frames; });
  const busy = (m1.TaskDuration - m0.TaskDuration) * 1000;
  return {
    name,
    wallMs: wall,
    ...frameStats(frames),
    mainThreadBusyPct: +((busy / wall) * 100).toFixed(1),
    rendererCpuMs: Math.round((cpu1.renderer - cpu0.renderer) * 1000),
    gpuCpuMs: Math.round((cpu1.gpu - cpu0.gpu) * 1000),
    ...traceBreakdown(trace),
    ...extra,
  };
}

const waitIdle = (page) => page.waitForFunction(() => !document.querySelector('.progress.active'), null, { timeout: 15000 });
const go = async (page, hash, settle = 1300) => {
  await page.evaluate((h) => (location.hash = h), hash);
  await waitIdle(page);
  await sleep(settle);
};

async function runOnce(browser, bcdp) {
  const context = await browser.newContext({ viewport: VIEW, deviceScaleFactor: 1 });
  // BLOCK=<regex>: abort matching requests (A/B runs, e.g. the same build without the event layer's data).
  if (process.env.BLOCK) await context.route(new RegExp(process.env.BLOCK), (r) => r.abort());
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send('Performance.enable');
  await cdp.send('Network.enable');
  await cdp.send('Network.setCacheDisabled', { cacheDisabled: true });
  let bytes = 0;
  cdp.on('Network.loadingFinished', (e) => (bytes += e.encodedDataLength));
  const ctx = { browser, page, cdp, bcdp };
  const results = [];

  // 1. Initial load (cold cache): navigation → map drawn with labels.
  const tLoad = Date.now();
  await page.goto(URL);
  await page.waitForFunction(() => document.querySelector('#app.ready') && document.querySelectorAll('.clabel:not(.hidden)').length > 0, null, { timeout: 30000 });
  const loadMs = Date.now() - tLoad;
  await sleep(1500); // initial fly-in
  await cdp.send('HeapProfiler.collectGarbage');
  const mLoad = await metrics(cdp);
  results.push({ name: 'load', loadMs, transferKB: Math.round(bytes / 1024), heapMB: +(mLoad.JSHeapUsedSize / 1048576).toFixed(1), domNodes: mLoad.Nodes });
  await cdp.send('Network.setCacheDisabled', { cacheDisabled: false });

  // 2. Idle at planet level (cost of anything that animates permanently).
  results.push(await measure(ctx, 'idle-planet', () => sleep(2000)));

  const cx = 560, cy = 380;
  // 3. Continuous zoom in and out at the planet level.
  results.push(await measure(ctx, 'zoom', async () => {
    await page.mouse.move(cx, cy);
    for (let i = 0; i < 60; i++) { await page.mouse.wheel(0, -60); await sleep(16); }
    for (let i = 0; i < 60; i++) { await page.mouse.wheel(0, 60); await sleep(16); }
  }));
  await go(page, '#/', 1200);

  // 4. Panning.
  results.push(await measure(ctx, 'pan', async () => {
    await page.mouse.move(300, 400);
    await page.mouse.down();
    for (let i = 0; i < 60; i++) { await page.mouse.move(300 + i * 8, 400 + Math.sin(i / 6) * 60); await sleep(16); }
    for (let i = 60; i > 0; i--) { await page.mouse.move(300 + i * 8, 400); await sleep(16); }
    await page.mouse.up();
  }));
  await go(page, '#/', 1200);

  // 5. Hovering across many countries.
  results.push(await measure(ctx, 'hover', async () => {
    for (let pass = 0; pass < 2; pass++)
      for (let i = 0; i < 90; i++) { await page.mouse.move(150 + i * 10, 260 + pass * 120 + Math.sin(i / 4) * 40); await sleep(16); }
  }));
  await page.mouse.move(5, 5);

  // 6. Selecting a country (fly + load + regions).
  results.push(await measure(ctx, 'select-country', async () => {
    const t = Date.now();
    await page.evaluate(() => (location.hash = '#/RUS'));
    await page.waitForFunction(() => document.querySelector('.regions-tint')?.getAttribute('d'), null, { timeout: 15000 });
    const regionsMs = Date.now() - t;
    await sleep(1300);
    return { regionsMs };
  }));

  // 6b. Zoom and pan inside a detailed country (Russia, 86 regions).
  results.push(await measure(ctx, 'zoom-country', async () => {
    await page.mouse.move(500, 330);
    for (let i = 0; i < 40; i++) { await page.mouse.wheel(0, -60); await sleep(16); }
    for (let i = 0; i < 40; i++) { await page.mouse.wheel(0, 60); await sleep(16); }
  }));

  // 7. Switching between levels.
  results.push(await measure(ctx, 'level-switch', async () => {
    await go(page, '#/RUS/RUS-2364');
    await go(page, '#/RUS/RUS-2364/1159128635');
    await go(page, '#/RUS/RUS-2364');
    await go(page, '#/RUS');
    await go(page, '#/');
  }));

  // 7b. Idle at city level (selection ring animations).
  await go(page, '#/RUS/RUS-2364/1159128635');
  results.push(await measure(ctx, 'idle-city', () => sleep(2000)));

  // 8. Repeated navigation between countries.
  const list = ['RUS', 'USA', 'CHN', 'BRA', 'FRA', 'DEU', 'IND', 'CAN', 'AUS', 'GBR', 'JPN', 'MEX', 'ZAF', 'ARG', 'IDN', 'NOR', 'TUR', 'IRN', 'KAZ', 'EGY'];
  await go(page, '#/');
  await cdp.send('HeapProfiler.collectGarbage');
  const before = await metrics(cdp);
  results.push(await measure(ctx, 'repeat-nav', async () => {
    for (const id of list) await go(page, `#/${id}`, 1100);
    await go(page, '#/', 1100);
  }));
  await cdp.send('HeapProfiler.collectGarbage');
  const after = await metrics(cdp);
  results.push({
    name: 'memory',
    heapBeforeMB: +(before.JSHeapUsedSize / 1048576).toFixed(1),
    heapAfterMB: +(after.JSHeapUsedSize / 1048576).toFixed(1),
    domNodesBefore: before.Nodes,
    domNodesAfter: after.Nodes,
    listenersBefore: before.JSEventListeners,
    listenersAfter: after.JSEventListeners,
  });
  await context.close();
  return results;
}

function median(nums) {
  const s = nums.filter((n) => typeof n === 'number').sort((a, b) => a - b);
  return s.length ? s[Math.floor((s.length - 1) / 2)] : undefined;
}

const server = await startServer();
const browser = await chromium.launch({ executablePath: BROWSER, headless: true, args: ['--disable-renderer-backgrounding', '--disable-background-timer-throttling'] });
const bcdp = await browser.newBrowserCDPSession();
try {
  const runs = [];
  for (let r = 0; r < RUNS; r++) runs.push(await runOnce(browser, bcdp));
  const merged = runs[0].map((row, i) => {
    const out = { name: row.name };
    for (const k of Object.keys(row)) if (k !== 'name') out[k] = typeof row[k] === 'string' ? row[k] : median(runs.map((run) => run[i][k]));
    return out;
  });
  fs.mkdirSync('bench', { recursive: true });
  fs.writeFileSync(`bench/${LABEL}.json`, JSON.stringify({ label: LABEL, runs: RUNS, browser: BROWSER, view: VIEW, results: merged }, null, 2));
  console.table(merged.filter((r) => 'fps' in r).map(({ name, fps, p95, worst, long, mainThreadBusyPct, rendererCpuMs, gpuCpuMs, script, style, layout, paint, raster, regionsMs }) => ({ name, fps, p95, worst, long, busy: mainThreadBusyPct, rCPU: rendererCpuMs, gCPU: gpuCpuMs, script, style, layout, paint, raster, regionsMs })));
  console.table(merged.filter((r) => !('fps' in r)));
  if (process.env.TOP) for (const r of merged) if (r.top) console.log(r.name, '=>', r.top);
} finally {
  await browser.close();
  server.kill();
}
