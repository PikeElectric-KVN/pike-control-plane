/**
 * Published-portal chrome settings — the `portal` key inside `app.config`.
 *
 * `app.config` is where app-level settings already live (`offline_enabled`,
 * `filter_chain`, `record_page_id`), and the portal
 * already loads the live app row to read them, so these need no new request
 * and take effect without a republish.
 *
 * Kept in its own module — the same role `pageLayout.ts` plays for per-page
 * metadata — so the portal, the settings card and the pages list all agree on
 * the key names.
 *
 * EVERY field defaults to what the portal does today. An app that has never
 * been configured, or whose config someone hand-edited into nonsense, renders
 * exactly as it did before this existed.
 */

import { isTheme } from '@/lib/themes'
import type { AppConfig, PortalConfig, PortalNavMode, PortalShellPosition } from '@/types/app'

export type { PortalConfig, PortalNavMode, PortalShellPosition }

export type ResolvedPortalConfig = Required<PortalConfig>

/** Below ~32px a band cannot hold a button; above ~320px it is a page, not chrome. */
export const SHELL_SIZE_MIN = 32
export const SHELL_SIZE_MAX = 320
export const SHELL_SIZE_DEFAULT = 64

const NAV_MODES: PortalNavMode[] = ['sidebar', 'tabs', 'none']
const SHELL_POSITIONS: PortalShellPosition[] = ['top', 'left']

export const PORTAL_DEFAULTS: ResolvedPortalConfig = {
  nav_mode: 'sidebar',
  // Null, not a palette name: with no app theme the portal must leave the
  // user's own choice alone, which is exactly what it did before this key
  // existed. Defaulting to 'light' here would silently reset every viewer.
  theme: null,
  home_page_id: null,
  shell_page_id: null,
  shell_position: 'top',
  shell_size: SHELL_SIZE_DEFAULT,
  show_search: true,
  show_notifications: true,
  show_ai_chat: true,
  show_theme_toggle: true,
  show_all_apps: true,
  show_version_badge: true,
  show_breadcrumb: true,
}

/** The `show_*` keys, so the settings UI can render one checkbox each without
 *  repeating the list (and without drifting from it). */
export const PORTAL_CHROME_KEYS = [
  'show_search',
  'show_notifications',
  'show_ai_chat',
  'show_theme_toggle',
  'show_all_apps',
  'show_version_badge',
  'show_breadcrumb',
] as const
export type PortalChromeKey = (typeof PORTAL_CHROME_KEYS)[number]

function str(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value.trim() : null
}

function bool(value: unknown, fallback: boolean): boolean {
  return typeof value === 'boolean' ? value : fallback
}

/**
 * Read `app.config.portal` into a fully-defaulted shape.
 *
 * Coerces rather than validates: this runs on every portal render and must
 * never throw, whatever is in the JSON column.
 */
export function readPortalConfig(
  config: AppConfig | null | undefined,
): ResolvedPortalConfig {
  const raw = (config?.portal ?? null) as PortalConfig | null
  if (!raw || typeof raw !== 'object') return { ...PORTAL_DEFAULTS }

  const navMode = NAV_MODES.includes(raw.nav_mode as PortalNavMode)
    ? (raw.nav_mode as PortalNavMode)
    : PORTAL_DEFAULTS.nav_mode
  const shellPosition = SHELL_POSITIONS.includes(raw.shell_position as PortalShellPosition)
    ? (raw.shell_position as PortalShellPosition)
    : PORTAL_DEFAULTS.shell_position
  const size = raw.shell_size == null ? NaN : Number(raw.shell_size)
  const shellSize = Number.isFinite(size)
    ? Math.min(SHELL_SIZE_MAX, Math.max(SHELL_SIZE_MIN, Math.round(size)))
    : SHELL_SIZE_DEFAULT

  return {
    nav_mode: navMode,
    // A retired or hand-edited palette name falls back to "no app theme"
    // rather than to a named one: an unknown value in `data-theme` renders the
    // portal unstyled, and the user's own choice is the safer thing to keep.
    theme: isTheme(raw.theme) ? raw.theme : PORTAL_DEFAULTS.theme,
    home_page_id: str(raw.home_page_id),
    shell_page_id: str(raw.shell_page_id),
    shell_position: shellPosition,
    shell_size: shellSize,
    show_search: bool(raw.show_search, true),
    show_notifications: bool(raw.show_notifications, true),
    show_ai_chat: bool(raw.show_ai_chat, true),
    show_theme_toggle: bool(raw.show_theme_toggle, true),
    show_all_apps: bool(raw.show_all_apps, true),
    show_version_badge: bool(raw.show_version_badge, true),
    show_breadcrumb: bool(raw.show_breadcrumb, true),
  }
}

/** Merge a partial change into `app.config`, ready for `appsApi.update`. */
export function writePortalConfig(
  config: AppConfig | null | undefined,
  patch: PortalConfig,
): Record<string, unknown> {
  const current = (config?.portal ?? {}) as PortalConfig
  return { ...(config ?? {}), portal: { ...current, ...patch } }
}

/** The snapshot's pages in the order set in App Settings › Page Order
 *  (`app.config.page_order`, written on every reorder). The snapshot's own order
 *  is frozen at publish, so without this a reorder needed a republish. Pages
 *  the saved order doesn't name keep their snapshot order, after the rest. */
export function orderPages<T extends { id: string }>(pages: T[], config: unknown): T[] {
  const order = (config as { page_order?: unknown } | null | undefined)?.page_order
  if (!Array.isArray(order) || !order.length) return pages
  const rank = new Map(order.filter((x): x is string => typeof x === 'string').map((id, i) => [id, i]))
  return pages
    .map((p, i) => ({ p, i }))
    .sort((a, b) => (rank.get(a.p.id) ?? order.length + a.i) - (rank.get(b.p.id) ?? order.length + b.i))
    .map(({ p }) => p)
}
