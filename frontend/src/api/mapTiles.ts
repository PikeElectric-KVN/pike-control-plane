import { apiClient } from './client'

/** A basemap source offered in App Settings. The key itself never travels. */
export interface BasemapProvider {
  id: string
  label: string
  needs_key: boolean
  signup_url: string
  notes: string
  max_zoom: number
  supports_dark: boolean
}

/** What a renderer needs to draw tiles. Holds no credential.
 *
 *  For a keyed provider the URLs are proxy templates already carrying a signed
 *  tile token; for a keyless one (OpenStreetMap) they are the provider's own
 *  absolute URLs, which the browser fetches directly. */
export interface BasemapConfig {
  provider: string
  label: string
  configured: boolean
  light_url: string
  dark_url: string
  attribution: string
  max_zoom: number
  /** Hosts for `{s}` when the browser fetches tiles itself; "" when proxied. */
  subdomains: string
}

/** The saved choice, for the settings card. `has_key` reports whether one is
 *  stored — the value is never returned. */
export interface BasemapSettings {
  provider: string
  configured: boolean
  has_key: boolean
  light_url?: string | null
  dark_url?: string | null
}

export interface BasemapUpdate {
  provider: string
  /** Leave undefined on a re-save that keeps the stored key. */
  key?: string
  light_url?: string | null
  dark_url?: string | null
  /** Fetch one tile before saving, so a bad key fails here and not on a map. */
  verify?: boolean
}

export const mapTilesApi = {
  providers: (): Promise<{ providers: BasemapProvider[]; default: string }> =>
    apiClient.get('/map-tiles/providers').then((r) => r.data),

  /** Any app member may read this — viewing a page means drawing its maps. */
  config: (appId: string): Promise<BasemapConfig> =>
    apiClient.get(`/apps/${appId}/map-tiles/config`).then((r) => r.data),

  settings: (appId: string): Promise<BasemapSettings> =>
    apiClient.get(`/apps/${appId}/map-tiles/settings`).then((r) => r.data),

  save: (appId: string, body: BasemapUpdate): Promise<BasemapSettings> =>
    apiClient.put(`/apps/${appId}/map-tiles/settings`, body).then((r) => r.data),

  clear: (appId: string): Promise<void> =>
    apiClient.delete(`/apps/${appId}/map-tiles/settings`).then(() => {}),
}
