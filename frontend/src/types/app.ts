export type AppStatus = 'draft' | 'published'

export interface FilterChainEntry {
  table_id: string
  label: string
  fk_to_parent: string | null  // FK column on THIS table pointing to parent table's id
}

export type PortalNavMode = 'sidebar' | 'tabs' | 'none'
export type PortalShellPosition = 'top' | 'left'

/** Published-portal chrome. Every field is optional and every default is the
 *  portal's original behaviour — see `pages/published/portalConfig.ts`, which
 *  owns the defaults and the coercion. */
export interface PortalConfig {
  /** How the portal advertises its pages. */
  nav_mode?: PortalNavMode
  /** The palette the portal OPENS in — one of `THEME_VALUES` in
   *  `lib/themes.ts`. A default, not a lock: where `show_theme_toggle` is on,
   *  a user's own pick still wins and is remembered. Null means "whatever the
   *  viewer last chose", which is the behaviour this existed to replace. */
  theme?: string | null
  /** Page the portal opens on when no page is in the URL. */
  home_page_id?: string | null
  /** A custom page rendered as chrome around every other page. */
  shell_page_id?: string | null
  shell_position?: PortalShellPosition
  /** Band height (top) or rail width (left), in px. */
  shell_size?: number
  show_search?: boolean
  show_notifications?: boolean
  show_ai_chat?: boolean
  show_theme_toggle?: boolean
  show_all_apps?: boolean
  show_version_badge?: boolean
  /** The breadcrumb above the page, built from where the user has actually
   *  been — the way out of a record page or a drilled-into page when the
   *  browser's own back button isn't there (an installed PWA, a kiosk, a
   *  tablet). Shows nothing while the user is on the home page. */
  show_breadcrumb?: boolean
}

export interface AppConfig {
  filter_chain?: FilterChainEntry[]
  /** Published-portal chrome — navigation style, home page, shell page. */
  portal?: PortalConfig
  /** When true, this published app is prewarmed for offline use across the
   *  whole portal — its data/pages are cached even when it's not the app the
   *  user currently has open. Defaults to false (not offline). */
  offline_enabled?: boolean
}

export interface App {
  id: string
  org_id: string
  name: string
  description: string | null
  icon: string | null
  icon_color: string | null
  status: AppStatus
  current_version_id: string | null
  created_by: string
  config: AppConfig | null
  // NOTE: `db_schema` used to live here. Apps no longer own a Postgres schema —
  // every app in an org shares the org's schema (`Org.db_schema`).
  created_at: string
  updated_at: string
}

export interface AppVersion {
  id: string
  app_id: string
  version_number: number
  snapshot: Record<string, unknown>
  release_notes: string | null
  published_by: string | null
  reverted_from: number | null
  created_at: string
  updated_at: string
}

export interface PublishRequest {
  release_notes?: string
}

export interface SchemaDiff {
  added: string[]
  removed: string[]
  modified: string[]
}
