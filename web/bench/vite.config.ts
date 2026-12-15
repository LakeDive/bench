import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

// Local development only: set BENCH_DATA_PROXY=https://bench.lakedive.org to read the
// published JSON indexes instead of building them from the `results` branch.
// Production builds are unaffected (Cloudflare Pages serves /data statically).
const dataProxy = process.env.BENCH_DATA_PROXY;
const proxy = dataProxy
  ? {
      '/data': { target: dataProxy, changeOrigin: true, secure: true },
      // Per-run artifacts (result.json, plans, profiles) live next to the SPA routes.
      '^/(runs|u)/[^/]+/.+\\.[a-z]+$': { target: dataProxy, changeOrigin: true, secure: true },
    }
  : undefined;

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // the docs pages import ../../docs/*.md
  server: { proxy, fs: { allow: ['../..'] } },
  preview: { proxy },
});
