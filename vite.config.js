import { defineConfig } from 'vite';

// The backend runs separately (backend/, FastAPI on 127.0.0.1:8000). In development and preview,
// /api is proxied to it, so the browser stays on one origin and no backend URL is hardcoded.
const api = { '/api': { target: process.env.PIS_API_URL || 'http://127.0.0.1:8000', changeOrigin: false } };

export default defineConfig({
  server: { proxy: api },
  preview: { proxy: api },
});
