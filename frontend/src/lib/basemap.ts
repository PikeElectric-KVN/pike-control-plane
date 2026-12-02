import { useQuery } from '@tanstack/react-query'
import { useTheme } from 'next-themes'

import { mapTilesApi } from '@/api/mapTiles'

/** Themes with a light surface — everything else gets the dark basemap. */
const LIGHT_THEMES = new Set(['light', 'lavender', 'sky', 'sage', 'blush', 'sand'])

/** Direct OpenStreetMap tiles. Used when the app's basemap config can't be
 *  reached (no app in scope, or the request failed) and as the last resort when
 *  the configured provider's tiles themselves fail — see `useBasemap`'s
 *  `degraded` flag. Keyless by design: a map that draws the wrong style still
 *  beats a grey rectangle. */
export const FALLBACK_TILES: BasemapTiles = {
  url: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
  attribution:
    '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  maxZoom: 19,
  subdomains: '',
  isDark: false,
  hasDarkStyle: false,
}

export interface BasemapTiles {
  url: string
  attribution: string
  maxZoom: number
  /** Hosts for `{s}`, when the browser fetches tiles itself. Empty otherwise. */
  subdomains: string
  /** The active app theme has a dark surface, so the map should read dark. */
  isDark: boolean
  /**
   * The provider actually ships a distinct dark style — i.e. asking for dark
   * gets different tiles, not the same ones back.
   *
   * The default keyless provider (OpenStreetMap) has no dark cartography, so
   * the backend returns the SAME url for both styles. Theme detection then
   * works perfectly and changes nothing: a dark theme picks the dark url and
   * gets light tiles. `isDark && !hasDarkStyle` is that case, and it is what
   * `ThemedTileLayer` darkens in CSS instead. Configure a provider that has a
   * real dark style (CARTO, MapTiler, Stadia, Mapbox) and this goes true, the
   * CSS stands down, and the map draws proper dark cartography.
   */
  hasDarkStyle: boolean
}

/** Turn a backend path into something an `<img>` can load.
 *
 *  `VITE_API_BASE_URL` is either a full URL (a deployed backend on its own
 *  host) or a relative path (nginx proxying /api on the same origin); the tile
 *  URL has to work in both. Mirrors what `CustomPageFrame` does for Pike.fetch.
 *
 *  A keyless provider comes back as the provider's own absolute URL rather than
 *  a backend path, so an absolute URL passes straight through.
 */
function absolute(path: string): string {
  if (/^https?:\/\//i.test(path)) return path
  const apiBase = (import.meta.env.VITE_API_BASE_URL ?? '/api/v1') as string
  const origin = apiBase.startsWith('http') ? new URL(apiBase).origin : ''
  return origin + path
}

/**
 * The tile layer this app's maps should draw on.
 *
 * For a keyed provider the URL points at the backend tile proxy, not at the
 * provider: the key is encrypted server-side and never reaches the browser, and
 * Leaflet loads tiles as plain `<img src>` which cannot carry an auth header, so
 * the proxy URL arrives with a short-lived signed token already in it. A keyless
 * provider (OpenStreetMap) comes back as its own URL — there is no credential to
 * hide, and OSM's tile policy wants each browser fetching its own tiles rather
 * than one server IP fetching everyone's.
 *
 * Configured per app in App Settings → Basemap.
 */
export function useBasemap(appId: string | undefined): BasemapTiles {
  const { resolvedTheme } = useTheme()
  const dark = !LIGHT_THEMES.has(resolvedTheme ?? '')

  const { data } = useQuery({
    queryKey: ['map-tile-config', appId],
    queryFn: () => mapTilesApi.config(appId!),
    enabled: !!appId,
    // The token inside a proxied URL lasts 12h; refresh well inside that so a
    // map left open overnight doesn't start 401-ing on pan.
    staleTime: 60 * 60 * 1000,
    retry: false,
  })

  if (!data) return { ...FALLBACK_TILES, isDark: dark }
  return {
    url: absolute(dark ? data.dark_url : data.light_url),
    attribution: data.attribution,
    maxZoom: data.max_zoom,
    subdomains: data.subdomains ?? '',
    isDark: dark,
    // Compared before `absolute()`, so a proxied provider is judged on the two
    // template urls the backend sent rather than on anything we derived.
    hasDarkStyle: data.dark_url !== data.light_url,
  }
}
