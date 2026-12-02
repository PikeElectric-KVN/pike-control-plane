import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import { VitePWA } from 'vite-plugin-pwa'
import fs from 'fs'
import path from 'path'

/**
 * Serve Leaflet's (and Chart.js's) browser build at a STABLE, unhashed URL under
 * /vendor/.
 *
 * AI-built custom pages run in a null-origin sandboxed iframe (see
 * CustomPageFrame) and can only pull in a library through a classic
 * `<script src>` / `<link rel=stylesheet>`, which — unlike modules, fetch and
 * fonts — are not CORS-gated. That means the URL has to be knowable at runtime
 * by string concatenation, so a hashed bundle asset is no use. Copied from
 * node_modules rather than vendored into git, so it tracks the npm version the
 * native map pages already use.
 */
function leafletSandboxAssets(): Plugin {
  const dist = path.resolve(__dirname, 'node_modules/leaflet/dist')
  const files: Record<string, string> = {
    'vendor/leaflet/leaflet.js': path.join(dist, 'leaflet.js'),
    'vendor/leaflet/leaflet.css': path.join(dist, 'leaflet.css'),
    // Chart.js rides the same route: AI pages and imported HTML apps draw
    // charts with the global `Chart`, which only a classic <script src> gives
    // them (see needsChartJs in CustomPageFrame).
    'vendor/chartjs/chart.umd.js': path.resolve(__dirname, 'node_modules/chart.js/dist/chart.umd.min.js'),
  }
  // leaflet.css refers to these relatively (the layers control, the default
  // marker); without them a map renders with broken-image icons.
  for (const img of fs.existsSync(path.join(dist, 'images')) ? fs.readdirSync(path.join(dist, 'images')) : []) {
    files[`vendor/leaflet/images/${img}`] = path.join(dist, 'images', img)
  }
  const MIME: Record<string, string> = { '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml' }
  return {
    name: 'pike-leaflet-sandbox-assets',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const key = (req.url ?? '').split('?')[0].replace(/^\//, '')
        const file = files[key]
        if (!file) return next()
        res.setHeader('Content-Type', MIME[path.extname(key)] ?? 'application/octet-stream')
        // The iframe's origin is "null", so this is a cross-origin request.
        res.setHeader('Access-Control-Allow-Origin', '*')
        res.end(fs.readFileSync(file))
      })
    },
    generateBundle() {
      for (const [fileName, file] of Object.entries(files)) {
        this.emitFile({ type: 'asset', fileName, source: fs.readFileSync(file) })
      }
    },
  }
}

export default defineConfig({
  plugins: [
    react(),
    leafletSandboxAssets(),
    // PWA is SCOPED to the published portal only (/published/*). The service
    // worker is registered manually (injectRegister: null) from inside the
    // portal tree, and only in production builds — so it never shadows the
    // /api dev proxy. The authoring app is never cached or served offline.
    VitePWA({
      registerType: 'prompt',
      injectRegister: null,
      scope: '/published/',
      includeAssets: ['favicon.ico', 'favicon-32.png', 'icons/*.png', 'brand/*.png'],
      manifest: {
        name: 'KBase Portal',
        short_name: 'KBase',
        description: 'KBase published portal',
        theme_color: '#1866C1',
        background_color: '#0f0f17',
        display: 'standalone',
        scope: '/published/',
        start_url: '/published/',
        icons: [
          { src: '/icons/pwa-192.png', sizes: '192x192', type: 'image/png' },
          { src: '/icons/pwa-512.png', sizes: '512x512', type: 'image/png' },
          { src: '/icons/pwa-maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
        ],
      },
      workbox: {
        // Take control on the FIRST load instead of waiting for a second visit.
        // Without clientsClaim the freshly-installed SW does not control the
        // already-open page, so it intercepts none of that session's requests —
        // the runtime cache (and the prewarm's fetches) stay empty and going
        // offline yields network errors until the user reloads a second time.
        // (We do NOT set skipWaiting: that would auto-activate new versions and
        // defeat the "Update available → Reload" prompt; first install activates
        // immediately anyway since there's no prior SW to wait behind.)
        clientsClaim: true,
        // Navigations only fall back to the SPA shell within the portal scope —
        // the rest of the app is explicitly denied so it stays network-only.
        navigateFallback: '/index.html',
        navigateFallbackAllowlist: [/^\/published(\/|$)/],
        navigateFallbackDenylist: [/^\/(?!published(\/|$)).*/],
        // Don't precache the giant source-map / leaflet image set; the portal
        // only needs the JS/CSS/HTML shell + fonts + icons.
        globPatterns: ['**/*.{js,css,html,woff2,svg,png,ico}'],
        // The app ships as a single ~3.5 MB chunk (not code-split). Raise the
        // precache size limit so the portal shell is cached for offline use.
        // Revisit if/when the portal gets its own split bundle.
        maximumFileSizeToCacheInBytes: 6 * 1024 * 1024,
        cleanupOutdatedCaches: true,
        runtimeCaching: [
          // IMPORTANT: these matchers are FUNCTIONS, not RegExps, and they test
          // `url.pathname` (never the full href). In production the API lives on
          // a SEPARATE ORIGIN (VITE_API_BASE_URL is an absolute backend URL), so
          // requests are cross-origin. Workbox only applies a RegExp urlPattern
          // to a cross-origin request when the regex matches the URL from the
          // very start (origin included) — a mid-URL regex like /\/api\/v1\/.../
          // is SILENTLY IGNORED cross-origin. That's why caching worked in dev
          // (same-origin /api proxy) but produced "network error" offline in
          // prod. A function matcher is applied to same- AND cross-origin
          // requests, and pathname is origin-independent, so this works in both.
          {
            // Published snapshot — the page list + custom-page content.
            urlPattern: ({ url }) => /\/api\/v1\/apps\/[^/]+\/published\/snapshot/.test(url.pathname),
            handler: 'NetworkFirst',
            options: {
              cacheName: 'published-snapshot-v1',
              networkTimeoutSeconds: 5,
              expiration: { maxEntries: 20, maxAgeSeconds: 60 * 60 * 24 },
              cacheableResponse: { statuses: [0, 200] },
            },
          },
          {
            // Widget / table / report data rendered inside published pages.
            //
            // The API uses FLAT resource URLs — e.g. table records live at
            // `/api/v1/tables/{id}/records`, reports at `/api/v1/reports/{id}/data`,
            // NOT nested under `/apps/{appId}/...`. The two alternations below
            // cover both the flat resource endpoints and the app-scoped list
            // endpoints widgets call.
            //
            // Known gap: a few widget reads are POSTs (e.g. `POST /views/{id}/run`
            // for chart/grid "view" mode). Workbox runtime routes only cache GETs,
            // so those rely on the TanStack IndexedDB cache (see publishedPrewarm).
            urlPattern: ({ url }) =>
              /\/api\/v1\/(tables|reports|forms|form-fields|fields|data-grids|sections|lookups|views|relationships)\//.test(url.pathname) ||
              /\/api\/v1\/apps\/[^/]+\/(tables|reports|forms|views|charts|kanbans|maps|timesheets|files|data-grids|lookups|sections|shared-tables|search|dashboards|designer)\b/.test(url.pathname),
            handler: 'NetworkFirst',
            options: {
              cacheName: 'published-widget-data-v1',
              networkTimeoutSeconds: 5,
              expiration: { maxEntries: 500, maxAgeSeconds: 60 * 60 * 24 },
              cacheableResponse: { statuses: [0, 200] },
            },
          },
          {
            // App metadata, current user, orgs, notifications shown in the portal
            // chrome. The current user is fetched from `/users/me` (the `auth/me`
            // alias is kept for safety); `orgs` covers the launcher's app list.
            urlPattern: ({ url }) => /\/api\/v1\/(users\/me|auth\/me|apps\/[^/]+$|orgs|notifications)/.test(url.pathname),
            handler: 'NetworkFirst',
            options: {
              cacheName: 'published-meta-v1',
              networkTimeoutSeconds: 5,
              expiration: { maxEntries: 60, maxAgeSeconds: 60 * 60 * 24 },
              cacheableResponse: { statuses: [0, 200] },
            },
          },
          // NOTE: there is deliberately no Google Fonts runtime cache here any
          // more. Inter / JetBrains Mono are self-hosted under /fonts and are
          // picked up by the `woff2` glob in globPatterns above, so they are
          // PRECACHED with the shell rather than fetched from a CDN on first
          // paint — which is what makes the portal render correctly offline.
        ],
      },
    }),
  ],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    port: 3000,
    // Mirrors the `Access-Control-Allow-Origin` that nginx.conf sets on /fonts/.
    // AI-built custom pages run in a sandboxed iframe without allow-same-origin,
    // so their origin is "null" and their font requests are cross-origin. Fonts
    // are CORS-restricted, so without this the self-hosted faces load in the app
    // but NOT inside generated pages — a difference that only shows up in dev.
    headers: {
      'Access-Control-Allow-Origin': '*',
    },
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  // `vite preview` serves the real production build (with the service worker).
  // Mirror the dev /api proxy so the PWA can reach the backend and we can test
  // offline data flows locally.
  preview: {
    port: 4173,
    headers: {
      'Access-Control-Allow-Origin': '*',
    },
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})
