/**
 * The theme catalogue — the one list of palettes the product ships.
 *
 * It lives here rather than in the Topbar because three unrelated places need
 * it and they must not disagree: the per-user picker in the Topbar, the
 * published portal's app-level default (`app.config.portal.theme`, coerced in
 * `pages/published/portalConfig.ts`), and the portal settings card that lets an
 * owner choose that default. A name present in one list and missing from
 * another is the worst case — the theme can be set, stored and shown as
 * selected, and then silently ignored by the renderer.
 *
 * Each `value` must have matching CSS in `index.css`; adding an entry here
 * without it renders the app unstyled rather than themed.
 *
 * The backend mirrors these values in `_PORTAL_THEMES`
 * (backend/app/system_tools/builder_handlers.py) so the AI builder cannot set a
 * theme the portal does not have. A test asserts the two agree.
 */
import {
  CloudSun, Flame, Flower, Heart, Leaf, Monitor, Moon, Sparkles, Sprout, Sun,
  Sunset, Wand2, Waves,
  type LucideIcon,
} from 'lucide-react'

export interface ThemeOption {
  value: string
  label: string
  icon: LucideIcon
  /** The swatch colour, so a picker can show the palette without rendering it. */
  color: string
}

export const LIGHT_THEMES: ThemeOption[] = [
  { value: 'light', label: 'Light', icon: Sun, color: '#1866C1' },
  { value: 'lavender', label: 'Lavender', icon: Wand2, color: '#9f7aea' },
  { value: 'sky', label: 'Sky', icon: CloudSun, color: '#0ea5e9' },
  { value: 'sage', label: 'Sage', icon: Sprout, color: '#22c55e' },
  { value: 'blush', label: 'Blush', icon: Flower, color: '#f43f5e' },
  { value: 'sand', label: 'Sand', icon: Sunset, color: '#f59e0b' },
]

export const DARK_THEMES: ThemeOption[] = [
  { value: 'dark', label: 'Dark', icon: Moon, color: '#3D8EEE' },
  { value: 'midnight', label: 'Midnight', icon: Sparkles, color: '#a78bfa' },
  { value: 'ocean', label: 'Ocean', icon: Waves, color: '#22d3ee' },
  { value: 'forest', label: 'Forest', icon: Leaf, color: '#34d399' },
  { value: 'rose', label: 'Rose', icon: Heart, color: '#fb7185' },
  { value: 'amber', label: 'Amber', icon: Flame, color: '#fbbf24' },
]

/** Follows the device rather than naming a palette, so it sits on its own. */
export const SYSTEM_THEME: ThemeOption = {
  value: 'system', label: 'System', icon: Monitor, color: '#94A3B8',
}

export const THEME_OPTIONS = {
  light: LIGHT_THEMES,
  dark: DARK_THEMES,
  system: SYSTEM_THEME,
}

/** Every selectable value, in display order. Derived, never hand-written. */
export const THEME_VALUES: string[] = [
  ...LIGHT_THEMES.map((t) => t.value),
  ...DARK_THEMES.map((t) => t.value),
  SYSTEM_THEME.value,
]

const LIGHT_THEME_VALUES = new Set(LIGHT_THEMES.map((t) => t.value))

export const isLightTheme = (t: string | undefined) => LIGHT_THEME_VALUES.has(t ?? '')

export const isTheme = (t: unknown): t is string =>
  typeof t === 'string' && THEME_VALUES.includes(t)
