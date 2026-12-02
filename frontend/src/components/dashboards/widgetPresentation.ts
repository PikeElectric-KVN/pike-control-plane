import type { CSSProperties } from 'react'
import type { CellDef, RowDef, TabDef, WidgetDef } from '@/pages/dashboards/DashboardBuilderPage'

/**
 * The presentation vocabulary shared by `WidgetCard`, the layout primitives and
 * the page builder's config panel.
 *
 * Pure module on purpose (no JSX, no hooks, and only *type* imports from the
 * builder page) so it can be pulled into any of them without a runtime import
 * cycle.
 *
 * The defaults here encode the product decision that a widget is **frameless**:
 * no title bar and no card border unless the author (or the AI builder) asks
 * for one. Pages authored before this existed carry neither key and so pick up
 * the new look — except for the legacy `hide_title` flag, which is still
 * honoured so pages that explicitly asked for no title bar are unchanged.
 */

export type WidgetChrome = 'none' | 'header'
/** `card` = the theme's own card surface. `outline` = border only, no fill.
 *  `filled` = tinted fill, no border. The latter two exist so `border_color` /
 *  `bg_color` have a frame to colour without also fighting `bg-card`. */
export type WidgetFrame = 'none' | 'card' | 'outline' | 'filled'
export type WidgetPad = 'none' | 'sm' | 'md' | 'lg'
export type WidgetAlign = 'left' | 'center' | 'right'

/** Widget types that never render the card's title row — they surface their own
 *  name internally (the data grid's toolbar) or are a single tile (count) or
 *  pure decoration. */
const NEVER_CHROMED = new Set([
  'data_grid', 'count', 'text', 'divider', 'spacer', 'image',
  // A control strip, not a tile: each control is labelled with its own column,
  // so a title over the row would be a heading for the page, not for the widget.
  'filter_bar',
  // A button says what it does on its face; a title bar above it would be the
  // same words twice.
  'action',
])

/** Widget types that default to a title bar. A visualisation carries no label
 *  of its own — a bar chart with no title is a picture of some bars, and the
 *  reader has to guess the measure — so for these the frameless default was
 *  costing more than the chrome it saved. Everything else still defaults to
 *  frameless; `config.chrome: 'none'` turns one of these off. */
const DEFAULT_CHROMED = new Set(['chart', 'map', 'kanban', 'schedule', 'timesheet', 'list', 'activity', 'progress'])

/** Body padding each widget type used before `config.pad` existed. Preserved so
 *  a widget with no `pad` set renders exactly as it did. */
const DEFAULT_PAD: Record<string, string> = {
  chart: 'p-3',
  kanban: 'p-3',
  schedule: 'p-3',
  form: 'p-4',
  table: 'p-4',
  report: 'p-4',
  // The composed widgets draw their own internal spacing but still need to be
  // held off the card edge — a KPI strip flush against the border reads as a
  // rendering accident.
  stat_group: 'p-1',
  progress: 'p-3',
  list: 'p-2',
  activity: 'p-2',
  rich_text: 'p-2',
  // Frameless, so the padding is only what keeps the controls off the widgets
  // either side of it rather than off a card edge.
  filter_bar: 'px-1 py-1',
}

const PAD_CLASS: Record<WidgetPad, string> = {
  none: '',
  sm: 'p-2',
  md: 'p-4',
  lg: 'p-6',
}

/** Vertical size of a spacer / the gap around a divider. */
export const GAP_CLASS: Record<WidgetPad, string> = {
  none: 'h-0',
  sm: 'h-2',
  md: 'h-6',
  lg: 'h-12',
}

/** Whether offering a title bar for this type makes any sense — used by the
 *  builder to decide if the Chrome control is worth showing. */
export function canChrome(type: string): boolean {
  return !NEVER_CHROMED.has(type)
}

// ── Frame ────────────────────────────────────────────────────────────────────

/** Widget types that default to the card surface.
 *
 *  A KPI strip draws a border and a tinted fill around every tile itself (see
 *  `StatTile`), so a chart sitting under one with no surface of its own reads as
 *  ink loose on the page rather than as a designed tile. Same reasoning as
 *  `DEFAULT_CHROMED` above: for a visualisation the frameless default was
 *  costing more than the chrome it saved.
 *
 *  Deliberately absent:
 *    • `data_grid` — brings its own bordered container and toolbar; a card round
 *      it is a second box.
 *    • `stat_group` — every tile inside is already framed; a card would
 *      double-box the strip.
 *    • the layout primitives — a divider in a card is not a divider.
 *
 *  `config.frame: 'none'` opts a widget back out. */
const DEFAULT_FRAMED = new Set([
  'chart', 'map', 'kanban', 'schedule', 'timesheet', 'list', 'activity', 'progress', 'count',
])

/** The frame this widget actually renders with, explicit setting or default.
 *  Exported so the builder's Frame control can label its empty option with the
 *  default instead of claiming a framed chart has no frame. */
export function widgetFrame(w: WidgetDef): WidgetFrame {
  const explicit = w.config?.frame
  if (explicit) return explicit
  return DEFAULT_FRAMED.has(w.type) ? 'card' : 'none'
}

// ── Row height ───────────────────────────────────────────────────────────────

/** Widget types whose height *is* their content. A KPI tile, a divider or a
 *  paragraph has an intrinsic height and nothing to grow into, so a row-height
 *  preset on one only opens a void beneath it — which is exactly what a row of
 *  `count` tiles set to 'short' looked like. Everything else (charts, grids,
 *  boards, embeds) genuinely benefits from a floor.
 *
 *  `list` and `activity` are deliberately absent: they scroll, so a fixed
 *  height is a legitimate choice for them. */
const SELF_SIZED = new Set([
  'count', 'stat_group', 'text', 'rich_text', 'divider', 'spacer', 'image', 'progress',
  'filter_bar',
])

/** Whether the Height control is worth offering for this type — the `canChrome`
 *  counterpart, used by the builder's config panel. */
export function canSize(type: string): boolean {
  return !SELF_SIZED.has(type)
}

/** Height classes for `row_height`.
 *
 *  'short' and 'tall' are DEFINITE heights, not floors. As a `min-h` the
 *  control could only ever make a widget taller — setting "Short" on a table
 *  of forty rows did nothing at all, and on a short one it opened 320px of
 *  dead space under the content instead of resizing anything. Neither is what
 *  the label promises. With a real height the card is exactly that tall and
 *  its body scrolls (see `isFixedHeight`, which the renderers use to make the
 *  body fill and scroll rather than sit at content height).
 *
 *  'auto' stays content-driven — each widget type keeps its own sensible
 *  bounds — and 'full' stays a floor plus `flex-1`, because it means "grow
 *  into the page" rather than a number: the flex-1 takes the stretched row's
 *  slack and the min-h keeps it from collapsing on a short page.
 *
 *  Empty for a self-sized type — the preset may be saved on the widget, but
 *  honouring it would only add dead space, so it is ignored at render time
 *  rather than migrated out of existing layouts. */
export function rowHeightClass(w: WidgetDef): string {
  if (SELF_SIZED.has(w.type)) return ''
  switch (w.row_height) {
    case 'short': return 'h-[320px]'
    case 'tall': return 'h-[640px]'
    case 'full': return 'min-h-[calc(100vh-12rem)] flex-1'
    default: return ''
  }
}

/** True when the card carries a definite height from its preset, so its body
 *  must fill and scroll instead of sitting at content height — and must not
 *  also be handed `h-full` by `fillsCell`, which would put two height
 *  declarations on one element and leave stylesheet order to pick a winner. */
export function isFixedHeight(w: WidgetDef | undefined): boolean {
  if (!w || SELF_SIZED.has(w.type)) return false
  return w.row_height === 'short' || w.row_height === 'tall'
}

/** True when this widget should stretch its row and cell to fill the page. The
 *  page renderers test this to decide whether to make the tab a flex column and
 *  the cell `col-span-full`; a self-sized widget must not trigger that, or it
 *  takes over a row it will never fill. */
export function isStretchHeight(w: WidgetDef | undefined): boolean {
  return !!w && w.row_height === 'full' && !SELF_SIZED.has(w.type)
}

/** Whether this widget's card should fill the height of its grid cell.
 *
 *  A page row is a CSS grid, so every *cell* already stretches to the tallest
 *  widget in the row — but the card inside the cell is an ordinary block, so it
 *  sat at content height and left the rest of the cell empty. That is what made
 *  a short funnel beside a taller bar chart read as a layout bug: two cards in
 *  one row ending at different places.
 *
 *  Self-sized types are excluded for the same reason `rowHeightClass` ignores
 *  them — stretching a KPI tile or a divider to match a tall chart beside it
 *  only adds dead space inside a visible frame.
 *
 *  Only applied where a widget really is one cell of a page row: the renderers
 *  pass `fill` for that case and omit it inside a `tabs` panel, where several
 *  cards stack in one flex column and a height of 100% each would overflow. */
export function fillsCell(w: WidgetDef): boolean {
  // A fixed preset has already stated the height; `h-full` on top of it would
  // be a second, competing declaration — see `isFixedHeight`.
  return !SELF_SIZED.has(w.type) && !isFixedHeight(w)
}

export function widgetChrome(w: WidgetDef): WidgetChrome {
  if (NEVER_CHROMED.has(w.type)) return 'none'
  const explicit = w.config?.chrome
  if (explicit === 'header' || explicit === 'none') return explicit
  // The legacy flag only ever meant "no title bar", and it must still win now
  // that some types are chromed by default.
  if (w.hide_title) return 'none'
  return DEFAULT_CHROMED.has(w.type) ? 'header' : 'none'
}

/** Structural classes for the frame. Colour is deliberately left to
 *  `frameStyle` for the variants that accept one, so a custom `border_color`
 *  doesn't have to out-specify a Tailwind class. */
export function frameClass(w: WidgetDef): string {
  const cfg = w.config ?? {}
  switch (widgetFrame(w)) {
    case 'card':
      // The theme's card surface. A custom border/background still overrides
      // it via frameStyle, which is why the border colour stays a class here.
      return 'rounded-lg border border-border bg-card'
    case 'outline':
      return 'rounded-lg border border-border'
    case 'filled':
      // No border — the tint is the frame. Falls back to the muted surface
      // when no `bg_color` is set, so 'filled' is never invisible.
      return cfg.bg_color ? 'rounded-lg' : 'rounded-lg bg-muted/40'
    default:
      return ''
  }
}

/** Hex colours from the same `ICON_COLORS` palette `accent` draws from.
 *
 *  `bg_color` is applied at ~12% alpha rather than solid: these tiles sit on
 *  both light and dark themes, and a solid brand fill turns the foreground text
 *  unreadable on one of them. The same trick `CountWidget` already uses for its
 *  icon chip. Returns undefined when neither key is set so the class-based
 *  frame is left completely alone. */
export function frameStyle(w: WidgetDef): CSSProperties | undefined {
  const cfg = w.config ?? {}
  if (!cfg.border_color && !cfg.bg_color) return undefined
  // Either key implies a shape, even on a widget whose `frame` is 'none' — a
  // colour with nothing to paint would read as "ignored".
  const style: CSSProperties = { borderRadius: 8 }
  if (cfg.border_color) {
    style.borderColor = cfg.border_color
    style.borderWidth = 1
    style.borderStyle = 'solid'
  }
  if (cfg.bg_color) style.backgroundColor = `${cfg.bg_color}1f`
  return style
}

export function padClass(w: WidgetDef): string {
  const explicit = w.config?.pad
  if (explicit) return PAD_CLASS[explicit]
  return DEFAULT_PAD[w.type] ?? ''
}

/** Padding for the title row. Frameless, the title sits nearly flush with the
 *  content under it; inside a card it has to clear the card's edge, or the
 *  heading reads as if it escaped the box. */
export function headerPadClass(w: WidgetDef): string {
  return widgetFrame(w) === 'none' ? 'px-1 pb-2' : 'px-3 pt-3 pb-2'
}

export function alignClass(a?: WidgetAlign): string {
  return a === 'center' ? 'text-center' : a === 'right' ? 'text-right' : 'text-left'
}

/** Flex `items-*` counterpart of `alignClass`, for tiles that stack children. */
export function alignItemsClass(a?: WidgetAlign): string {
  return a === 'center' ? 'items-center' : a === 'right' ? 'items-end' : 'items-start'
}

/** Flex `justify-*` counterpart, for laying a single child out on the main axis. */
export function justifyClass(a?: WidgetAlign): string {
  return a === 'center' ? 'justify-center' : a === 'right' ? 'justify-end' : 'justify-start'
}

/** `config.accent` holds a hex from `ICON_COLORS` (the same palette page icons
 *  use). Unset = inherit the theme's foreground. */
export function accentStyle(accent?: string): CSSProperties | undefined {
  return accent ? { color: accent } : undefined
}

/** Responsive column map for a page row. Shared by the authenticated page
 *  renderer and the published portal so a 4-up KPI row stacks on a phone
 *  instead of producing four unreadable slivers. */
export const ROW_GRID_CLASS: Record<number, string> = {
  1: 'grid grid-cols-1',
  2: 'grid grid-cols-1 sm:grid-cols-2',
  3: 'grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3',
  4: 'grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4',
}

export function rowGridClass(columns: number): string {
  return ROW_GRID_CLASS[columns] ?? ROW_GRID_CLASS[4]
}

// ── Asymmetric rows ──────────────────────────────────────────────────────────

/** Widths a row can be cut into, in twelfths. */
export const CELL_WIDTHS = {
  full: 12,
  'three-quarters': 9,
  'two-thirds': 8,
  half: 6,
  'one-third': 4,
  'one-quarter': 3,
} as const

export type CellWidth = keyof typeof CELL_WIDTHS

/** Written out in full rather than built with a template string: Tailwind's
 *  JIT scanner reads source *text*, so `md:col-span-${n}` is never emitted. */
const CELL_SPAN_CLASS: Record<number, string> = {
  1: 'md:col-span-1', 2: 'md:col-span-2', 3: 'md:col-span-3',
  4: 'md:col-span-4', 5: 'md:col-span-5', 6: 'md:col-span-6',
  7: 'md:col-span-7', 8: 'md:col-span-8', 9: 'md:col-span-9',
  10: 'md:col-span-10', 11: 'md:col-span-11', 12: 'md:col-span-12',
}

/** Same map without the breakpoint, for the builder canvas — see
 *  `builderRowLayout`. */
const BUILDER_SPAN_CLASS: Record<number, string> = {
  1: 'col-span-1', 2: 'col-span-2', 3: 'col-span-3',
  4: 'col-span-4', 5: 'col-span-5', 6: 'col-span-6',
  7: 'col-span-7', 8: 'col-span-8', 9: 'col-span-9',
  10: 'col-span-10', 11: 'col-span-11', 12: 'col-span-12',
}

const clampSpan = (n: number): number => Math.min(12, Math.max(1, Math.round(n)))

/** True when the row wants explicit widths rather than N equal slots. */
export function rowHasSpans(row: RowDef): boolean {
  return (row.cells ?? []).some(c => typeof c.span === 'number')
}

/** The span a cell occupies, falling back to an equal share of the row. */
export function cellSpan(cell: CellDef, columns: number): number {
  return clampSpan(cell.span ?? 12 / Math.max(1, columns))
}

export interface RowLayout {
  /** Grid classes for the row element. */
  gridClass: string
  /** Column classes for one cell. `''` in the equal-slots case. */
  spanClass: (cell: CellDef) => string
}

/**
 * How to lay a row out.
 *
 * A row is one of two things, and the distinction is what keeps every page
 * saved before this existed rendering byte-identically:
 *
 *   • **N equal slots** — no cell carries a `span`. Falls through to the
 *     original `ROW_GRID_CLASS`, including the `sm:grid-cols-2` intermediate
 *     step a 3-up row gets on a tablet, which a flat 12-column grid would lose.
 *   • **Twelfths** — some cell carries a `span`. The row becomes a 12-column
 *     grid from `md` up and each cell takes the width it asked for; cells with
 *     no span keep an equal share. Below `md` everything stacks full-width,
 *     exactly as the equal-slots case does, because a two-thirds column on a
 *     phone is not two-thirds of anything worth reading.
 */
export function rowLayout(row: RowDef): RowLayout {
  if (!rowHasSpans(row)) {
    return { gridClass: rowGridClass(row.columns), spanClass: () => '' }
  }
  return {
    gridClass: 'grid grid-cols-1 md:grid-cols-12',
    spanClass: (cell) => CELL_SPAN_CLASS[cellSpan(cell, row.columns)],
  }
}

/** `rowLayout` for the builder canvas, which sits in a narrow panel and so
 *  never applies the responsive stacking — an author editing a 67/33 row needs
 *  to see 67/33, not two stacked blocks. */
export function builderRowLayout(row: RowDef): RowLayout {
  if (!rowHasSpans(row)) {
    const cols: Record<number, string> = {
      1: 'grid grid-cols-1', 2: 'grid grid-cols-2',
      3: 'grid grid-cols-3', 4: 'grid grid-cols-4',
    }
    return { gridClass: cols[row.columns] ?? cols[4], spanClass: () => '' }
  }
  return {
    gridClass: 'grid grid-cols-12',
    spanClass: (cell) => BUILDER_SPAN_CLASS[cellSpan(cell, row.columns)],
  }
}

// ── Role gating ──────────────────────────────────────────────────────────────

/**
 * ⚠️ `config.visible_to_roles` HIDES A WIDGET. IT DOES NOT SECURE THE DATA.
 *
 * The rows behind a hidden widget are still fetchable by anyone whose role can
 * read the table — the same caveat `PageLayoutMeta.hidden` carries for pages.
 * Table permissions, field permissions and row security filters are the real
 * boundary; this is a layout tool for keeping a manager's band off an
 * inspector's copy of the page.
 *
 * Matching is by role NAME, case- and whitespace-insensitive, because that is
 * the vocabulary every other builder key uses. An empty or absent list means
 * "everyone". An org admin — or anyone whose role is literally `Admin`, which
 * is what `/my-membership` reports for implicit admins — always sees
 * everything, so a page can't be gated away from the person maintaining it.
 */
export interface ViewerRole {
  role_name?: string
  is_org_admin?: boolean
}

/** The role names a widget is gated to, or `[]` for "no gate". */
export function widgetRoleGate(widget: WidgetDef): string[] {
  const raw = (widget.config as { visible_to_roles?: unknown } | undefined)?.visible_to_roles
  if (!Array.isArray(raw)) return []
  return raw.map((r) => String(r ?? '').trim()).filter(Boolean)
}

export function roleAllows(gate: string[], viewer: ViewerRole | null | undefined): boolean {
  if (gate.length === 0) return true
  // No membership yet (the call failed, or the viewer isn't a member in a way
  // we can read): fall back to VISIBLE. Hiding a widget from someone entitled
  // to see it is the worse failure, and this was never the security boundary.
  if (!viewer) return true
  const mine = (viewer.role_name ?? '').trim().toLowerCase()
  if (viewer.is_org_admin || mine === 'admin') return true
  return gate.some((r) => r.toLowerCase() === mine)
}

/** Convenience for the two page shells: is this widget visible to this viewer? */
export function widgetVisibleTo(widget: WidgetDef, viewer: ViewerRole | null | undefined): boolean {
  return roleAllows(widgetRoleGate(widget), viewer)
}

/**
 * The cells of a row that this viewer should see, or `null` when the row held
 * widgets and every one of them is gated away — the caller drops the row
 * entirely, so a hidden band leaves no gap where a band used to be.
 *
 * `pending` is true while the membership lookup is in flight: gated widgets are
 * withheld until it settles, so a restricted widget never flashes on screen,
 * while ungated ones (the overwhelming majority) render immediately.
 */
export function visibleRowCells(
  row: RowDef,
  viewer: ViewerRole | null | undefined,
  pending = false,
): CellDef[] | null {
  const cells = (row.cells ?? []).filter((cell) => {
    if (!cell.widget) return true // an empty slot still holds the row's shape
    const gate = widgetRoleGate(cell.widget)
    if (gate.length === 0) return true
    if (pending) return false
    return roleAllows(gate, viewer)
  })
  const hadWidget = (row.cells ?? []).some((c) => !!c.widget)
  if (hadWidget && !cells.some((c) => !!c.widget)) return null
  return cells
}

// ── Duplicate page title ─────────────────────────────────────────────────────

const normalizeTitle = (s: string): string => s.trim().replace(/\s+/g, ' ').toLowerCase()

/** True for a `text` widget that is just the page name again. */
function isPageTitleEcho(w: WidgetDef | undefined, pageName: string): boolean {
  if (!w || w.type !== 'text') return false
  if (w.config?.text_variant !== 'title') return false
  return normalizeTitle(w.config?.text ?? '') === normalizeTitle(pageName)
}

/**
 * The page name belongs to the shell — the page header in the app, the portal
 * header when published. Pages built while the AI builder's recipe called for
 * one still open with a `text` widget repeating that name, so the title prints
 * twice.
 *
 * Rather than migrate saved layouts, both renderers drop that widget at render
 * time. Deliberately narrow — it must be the *first* widget on the tab, a
 * `text` in the `title` variant, and its text must match the page name — so it
 * can never eat a heading the author meant to be there.
 *
 * The removed widget comes back out so the caller can use its `text_secondary`
 * as the page description when the page itself carries none; that subtitle is
 * usually the one thing the title widget contributed.
 */
export function stripDuplicateTitle(
  tab: TabDef | undefined,
  pageName: string | null | undefined,
): { tab: TabDef | undefined; removed: WidgetDef | null } {
  if (!tab || !pageName?.trim()) return { tab, removed: null }

  // Legacy flat layout: the first entry is the first widget.
  if (!tab.rows?.length) {
    const first = tab.widgets?.[0]
    if (!isPageTitleEcho(first, pageName)) return { tab, removed: null }
    return { tab: { ...tab, widgets: (tab.widgets ?? []).slice(1) }, removed: first! }
  }

  // Row layout: the first widget is the first *occupied* cell in row order —
  // an AI-built page often leads with a 1-column row holding only the title.
  for (const row of tab.rows) {
    const cellIndex = (row.cells ?? []).findIndex((c) => !!c.widget)
    if (cellIndex === -1) continue // a placeholder row — keep looking
    const first = row.cells[cellIndex].widget
    if (!isPageTitleEcho(first, pageName)) return { tab, removed: null }
    const cells = row.cells.map((c, i) => (i === cellIndex ? { ...c, widget: undefined } : c))
    const rows: RowDef[] = cells.some((c) => c.widget)
      ? tab.rows.map((r) => (r.id === row.id ? { ...r, cells } : r))
      : tab.rows.filter((r) => r.id !== row.id) // nothing left in it — drop the row
    return { tab: { ...tab, rows }, removed: first! }
  }

  return { tab, removed: null }
}
