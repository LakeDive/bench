import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { readFileSync } from 'node:fs';

// The release the docs page shows in its commands (v0.2.0), from package.json.
const version = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8')).version as string;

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
  define: { __LAKEDIVE_VERSION__: JSON.stringify(`v${version}`) },
  server: { proxy },
  preview: { proxy },
});
