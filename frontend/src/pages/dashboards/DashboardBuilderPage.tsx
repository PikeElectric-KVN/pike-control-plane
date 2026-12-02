import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { viewsApi } from '@/api/views'
import type { ViewRecord } from '@/api/views'
import { useParams, useNavigate } from 'react-router-dom'
import { useState, useEffect, useCallback } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import {
  DndContext, PointerSensor, useSensor, useSensors, closestCenter,
  type DragEndEvent, type DraggableAttributes, type DraggableSyntheticListeners,
} from '@dnd-kit/core'
import {
  SortableContext, horizontalListSortingStrategy, useSortable, arrayMove,
} from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import {
  ArrowLeft, ArrowUp, ArrowDown, Plus, Trash2, Eye, Save, GripVertical,
  FileText, BarChart2, Pencil, Check, X, Settings2, ChevronDown, Table2, Grid3x3, KanbanSquare, CalendarDays, Map, Link2,
  // icon picker pool
  LayoutDashboard, Users, Bell, Mail, Star, Bookmark, Flag, Tag, Folder, Archive,
  ShoppingCart, Package, Truck, CreditCard, DollarSign, Globe, Home, Building2, Briefcase,
  Wrench, Zap, Activity, TrendingUp, PieChart, Database, Layers, Smile,
  // extra icons
  BarChart, LineChart, ScatterChart, AreaChart, Sigma, Hash, Percent,
  User, UserCircle, UserCheck, UserPlus, UsersRound, Contact, BadgeCheck,
  Calendar, Clock, AlarmClock, Timer, Hourglass, CalendarClock, CalendarCheck,
  Inbox, Send, MessageSquare, MessageCircle, MessagesSquare, AtSign, Phone, PhoneCall,
  Search, Filter, SlidersHorizontal, List, ListOrdered, ListChecks, LayoutList,
  Grid2X2, Grid3X3, TableProperties, Rows3, Columns3,
  FolderOpen, FolderPlus, FolderKanban, FileSpreadsheet, FileBarChart, FilePieChart, FileCheck, FileSearch, FileCode, FilePlus,
  Image, ImagePlus, Video, Music, Mic, Camera, Aperture,
  MapPin, Navigation, Compass, Route, Plane, Car, Bike, Train, Ship,
  Heart, ThumbsUp, Award, Trophy, Target, Flame, Rocket, Lightbulb,
  Lock, Unlock, Shield, ShieldCheck, Key, Eye as EyeIcon, EyeOff, Fingerprint,
  Cloud, CloudUpload, CloudDownload, Wifi, Server, HardDrive, Cpu, Monitor,
  Code, Terminal, GitBranch, GitCommit, Bug, Workflow,
  Sun, Moon, Sunset, Leaf, TreePine, Flower2, Earth,
  Building, Warehouse, Store, Hotel, Hospital, School, Landmark,
  ClipboardList, Clipboard, ClipboardCheck, NotepadText, BookOpen, Book, Library, GraduationCap,
  Wallet, Receipt, Coins, TrendingDown, PiggyBank, BanknoteIcon,
  ChefHat, UtensilsCrossed, Coffee, Wine, Apple,
  Dumbbell, Stethoscope, Pill, HeartPulse,
  Headphones, Speaker, Radio, Tv, Gamepad2, Puzzle,
  Construction, HardHat, Hammer, Cog, Factory,
  Handshake, Network, Share2, GitMerge, Webhook,
  AlertCircle, AlertTriangle, Info, CheckCircle, XCircle, HelpCircle,
} from 'lucide-react'
import { type LucideIcon } from 'lucide-react'
import { cn } from '@/utils/cn'
import { dashboardsApi, reportsApi } from '@/api/reports'
import type { ChartConfig, Dashboard } from '@/types/report'
import type { ColumnFilter } from '@/types/savedView'
import { formsApi } from '@/api/forms'
import { tablesApi } from '@/api/tables'
import { dataGridsApi } from '@/api/dataGrids'
import { workflowsApi } from '@/api/workflows'
import { rolesApi } from '@/api/roles'
import { MIN_REFRESH_SECONDS } from '@/lib/widgetRefresh'
import { agentsApi } from '@/api/agents'
import { sectionsApi } from '@/api/sections'
import { Sparkles, Type, Minus, StretchVertical, AlignLeft, LayoutGrid, Play, RefreshCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { RuntimePicker } from '@/components/RuntimePicker'
import { PageVisibilityToggle } from '@/components/dashboards/PageVisibilityToggle'
import { builderRowLayout, canChrome, canSize, widgetChrome, widgetFrame } from '@/components/dashboards/widgetPresentation'
import type { PageLayoutMeta } from './pageLayout'

// ── Types ────────────────────────────────────────────────────────────────────

export type TableViewType = 'grid'

/** How far back a KPI's delta looks. `week` uses the locale's week start. */
export type DeltaPeriod = 'week' | 'month' | 'quarter' | 'year'

/** How a KPI turns rows into a number. `count` is the row total and needs no
 *  `measure`; the rest reduce a numeric column, so "Total Pipeline" is a `sum`
 *  of `amount` rather than a figure someone has to keep by hand. */
export type StatAggregate = 'count' | 'sum' | 'avg' | 'min' | 'max'

/** One figure in a `stat_group` strip or a `progress` bar.
 *
 *  The number is either derived from records (`table_id`, or `view_id` with
 *  `source_type: 'view'`) or stated outright (`value`) — a quota, a target, a
 *  figure kept by hand. `target` is read only by `progress`, where the pair is
 *  the whole point; a stat tile ignores it. */
export interface StatDef {
  label: string
  source_type?: 'table' | 'view'
  table_id?: string
  view_id?: string
  /** Narrows the source to a slice — "Open Deals" without a saved view having
   *  to exist for it. ANDed with whatever the page's charts have selected. */
  filters?: ColumnFilter[]
  /** Defaults to counting rows. Anything else needs `measure`. */
  aggregate?: StatAggregate
  /** Numeric field `aggregate` reduces. Ignored when aggregating is `count`. */
  measure?: string
  /** Fixed number. Wins over the derived source when both are given. */
  value?: number
  /** `progress` only: what `value` is being measured against. */
  target?: number
  format?: 'number' | 'compact' | 'currency' | 'percent'
  /** Key of PAGE_ICON_MAP, and a hex from ICON_COLORS — as on a `count` tile. */
  icon?: string
  accent?: string
  /** Static second line. For a computed trend use `delta_date_field` instead. */
  caption?: string
  /** Date/datetime field the period-over-period delta is measured over. Unset
   *  = no delta line. */
  delta_date_field?: string
  delta_period?: DeltaPeriod
}

export interface WidgetConfig {
  page_size?: number
  show_pagination?: boolean
  view_type?: TableViewType
  // ── Presentation, common to every widget type ──────────────────────────────
  // Resolved in components/dashboards/widgetPresentation.ts. All optional, and
  // all default to the frameless look: no title bar, no card border. `accent`
  // holds a hex from ICON_COLORS, `icon` a key of PAGE_ICON_MAP.
  chrome?: 'none' | 'header'
  frame?: 'none' | 'card' | 'outline' | 'filled'
  pad?: 'none' | 'sm' | 'md' | 'lg'
  align?: 'left' | 'center' | 'right'
  accent?: string
  icon?: string
  /** Hexes from the same ICON_COLORS palette as `accent`. `bg_color` is painted
   *  at low alpha (see `frameStyle`) so a tile stays readable on dark themes. */
  border_color?: string
  bg_color?: string
  /** ⚠️ HIDES the widget from anyone whose role isn't listed. It does NOT
   *  secure the data behind it — table/field/row permissions are the boundary,
   *  the same caveat `PageLayoutMeta.hidden` carries for a whole page. Role
   *  NAMES, matched case-insensitively; empty/absent = visible to everyone;
   *  org admins and the `Admin` role always see everything. See `roleAllows`. */
  visible_to_roles?: string[]
  /** Re-read this widget's data every N seconds (floored at
   *  MIN_REFRESH_SECONDS). Unset inherits the page's `refresh_seconds`.
   *  Polling pauses while the tab is hidden — see lib/widgetRefresh. */
  refresh_seconds?: number
  // text widget
  text?: string
  text_secondary?: string
  text_variant?: 'title' | 'heading' | 'subheading' | 'body' | 'caption'
  // image widget
  image_url?: string
  image_fit?: 'contain' | 'cover'
  image_height?: number
  image_rounded?: boolean
  // link widget — a navigation button. 'back' walks the viewer's history and
  // falls back to `target_dashboard_id` (else the portal home) when there is none.
  link_type?: 'page' | 'url' | 'back'
  target_dashboard_id?: string
  target_url?: string
  button_label?: string
  button_variant?: 'default' | 'outline' | 'secondary'
  // ── action widget — the one widget that writes ─────────────────────────────
  /** Resolved from `config.workflow` (a name) by the builder tool. */
  workflow_id?: string
  /** Shown in a confirm step before the run. Unset = one click, no prompt —
   *  right for a report, wrong for anything that sends mail. */
  confirm_text?: string
  /** Replaces the generic "Workflow finished" toast on success. */
  success_message?: string
  /** chart widget — an inline chart, rendered without a saved Report.
   *
   *  A chart widget normally points `source_id` at a chart Report, which means
   *  two round trips to build one chart and a blank widget whenever the id is
   *  wrong. `chart_spec` carries the same object a Report's `config` holds, so
   *  the renderer, the cross-filter wiring and every presentation key are
   *  shared — there is simply no row to get out of step with. Inline wins when
   *  a widget somehow has both. */
  chart_spec?: ChartConfig
  // count widget (a.k.a. the stat tile). `icon`/`accent`/`align` above style it.
  count_source_type?: 'table' | 'view'
  count_table_id?: string
  count_view_id?: string
  /** Narrows the tile to a slice of its table — "Open Deals" with no saved view
   *  standing behind it. ANDed with the page's chart selection. */
  count_filters?: ColumnFilter[]
  /** Defaults to counting rows; `sum`/`avg`/`min`/`max` reduce `measure`
   *  instead, which is what makes a money KPI possible. */
  aggregate?: StatAggregate
  measure?: string
  stat_size?: 'sm' | 'md' | 'lg'
  stat_format?: 'number' | 'compact' | 'currency' | 'percent'
  /** Static line under the label. For a trend, set `delta_date_field` below
   *  and let the widget compute it. */
  stat_caption?: string
  /** Computed trend: the count over this date field for the period so far,
   *  against the same slice of the period before. Unset = no trend line. */
  delta_date_field?: string
  delta_period?: DeltaPeriod
  /** stat_group widget — the whole KPI strip as one widget, so the tiles align
   *  structurally instead of depending on how the row was packed. */
  stats?: StatDef[]
  /** progress widget — goal-vs-actual bars (quota attainment, coverage). */
  progress_items?: StatDef[]
  // list / activity widgets — a short, readable slice of one table, sorted and
  // capped server-side. `list_date_field` is the timeline's timestamp; on a
  // `list` it is only used as the default sort. `record_page_id` (below) makes
  // each row open that record.
  list_table_id?: string
  list_title_field?: string
  list_meta_field?: string
  list_badge_field?: string
  list_date_field?: string
  list_sort_field?: string
  list_sort_dir?: 'asc' | 'desc'
  /** 1–25. Defaults to 5 — past that, a data grid is the better widget. */
  list_limit?: number
  // filter_bar widget — the table its controls filter, and which of that
  // table's columns to expose. Empty `filter_fields` = the handler picks the
  // closed-set and date columns, the way `list` picks its title field.
  filter_table_id?: string
  filter_fields?: string[]
  /** tabs widget — the panels it switches between. */
  panels?: TabPanelDef[]
  /** rich_text widget — Markdown-ish source: paragraphs, `-` bullets, `#`/`##`
   *  headings, `**bold**`, `*italic*`, `` `code` `` and `[text](url)`. Parsed
   *  into elements, never injected as HTML. */
  rich_text?: string
  // agent widget — builder-locked runtime the published app runs the agent's
  // tool calls on (undefined = Auto/in-process). Captured in the publish snapshot.
  runtime_id?: string
  // section widget — id of the reusable Section to embed.
  section_id?: string
  // Master-detail (record pages). On a data_grid widget, `record_page_id` is
  // the page each row can open — the grid renders an "open record" affordance
  // that navigates there with ?record=<row id>; on a kanban it is what a card
  // click opens, since a card is one record. On a form widget,
  // `record_source: 'url'` makes the form hydrate from that ?record= param
  // instead of opening blank. Set together by ai_builder.create_record_page.
  // Distinct from `drill_*` below: that carries a *selection* (many rows) as
  // `?filters=`, this carries one record id.
  record_page_id?: string
  record_source?: 'url'
  // Drill-down, for any widget that can publish a selection (a chart slice, a
  // kanban column). Clicking always cross-filters the page in place; when a
  // target is configured the widget also offers an "Open …" action that
  // navigates there carrying the selection as `?filters=` (see utils/crossFilter).
  // `drill_label` is the target's name captured at authoring time so the button
  // can name it without a fetch — the Published Portal is anonymous and cannot
  // read the pages/grids APIs.
  drill_kind?: 'page' | 'data_grid'
  drill_page_id?: string
  drill_grid_id?: string
  drill_label?: string
}

/** One panel of a `tabs` widget.
 *
 *  `widgets` holds ordinary `WidgetDef`s and they render through the same
 *  `WidgetCard` everything else does, so a chart in a panel is the same chart it
 *  would be on the page. The nesting is deliberately capped at one level: a
 *  `tabs` (or a `section`, which can contain one) is rejected as a child, both
 *  by the builder and by `_build_tab_panels` server-side. Content two clicks
 *  deep is content nobody finds, and unbounded nesting is an unbounded renderer.
 *
 *  Panels stack their widgets full-width rather than re-implementing the page's
 *  row/column grid — a grid inside a tile inside a grid reads as a bug. */
export interface TabPanelDef {
  id: string
  label: string
  widgets: WidgetDef[]
}

/** The sourceless layout widgets offered in the library's "Layout" group, with
 *  the config each one starts life with. Placement needs no special case — a
 *  primitive is placed exactly like a link widget (empty `source_id`). */
const LAYOUT_PRIMITIVES: {
  type: WidgetDef['type']; label: string; icon: LucideIcon; config: WidgetConfig
}[] = [
  { type: 'text', label: 'Text / Heading', icon: Type, config: { text_variant: 'heading', text: '' } },
  { type: 'divider', label: 'Divider', icon: Minus, config: { pad: 'sm' } },
  { type: 'spacer', label: 'Spacer', icon: StretchVertical, config: { pad: 'md' } },
  { type: 'image', label: 'Image', icon: Image, config: { image_fit: 'contain', image_height: 160 } },
  { type: 'rich_text', label: 'Rich Text', icon: AlignLeft, config: { rich_text: '' } },
]

/** The data-backed widgets that still have no `source_id`: every source they
 *  read lives in their own `config`. Placed exactly like a layout primitive,
 *  then filled in from the config panel — which is also why the AI builder can
 *  emit one in a single `add_dashboard_widget` call. */
const COMPOSED_WIDGETS: {
  type: WidgetDef['type']; label: string; icon: LucideIcon; config: WidgetConfig
}[] = [
  { type: 'count', label: 'Record Count', icon: Hash, config: { count_source_type: 'table' } },
  {
    type: 'stat_group',
    label: 'Metric Strip',
    icon: LayoutGrid,
    config: { stats: [{ label: 'Metric', source_type: 'table' }] },
  },
  {
    type: 'progress',
    label: 'Goal Progress',
    icon: Target,
    config: { progress_items: [{ label: 'Goal', value: 0, target: 100 }] },
  },
  { type: 'list', label: 'Record List', icon: List, config: { list_limit: 5, list_sort_dir: 'desc' } },
  { type: 'activity', label: 'Activity Feed', icon: Clock, config: { list_limit: 5, list_sort_dir: 'desc' } },
  { type: 'filter_bar', label: 'Filter Bar', icon: Filter, config: {} },
]

export interface ChildSection {
  id: string
  relationship_id: string
  child_table_id: string
  child_table_name: string
  fk_column: string
  label: string
  columns: string[]
  column_labels: Record<string, string>
  /** Tab index the section belongs to in a tabbed form. `null` / undefined
   *  = unassigned (shows on every tab when the form has no tabs at all). */
  tab_index?: number | null
}

export interface WidgetDef {
  id: string
  type: 'form' | 'report' | 'table' | 'data_grid' | 'kanban' | 'schedule' | 'chart' | 'map' | 'timesheet' | 'link' | 'count' | 'agent' | 'section'
    // Layout primitives: no data source, pure presentation. They exist so a
    // page can say something (a heading, a caption, a logo) and group its
    // content, instead of being an undifferentiated stack of data widgets.
    | 'text' | 'divider' | 'spacer' | 'image' | 'rich_text'
    // Composed widgets: no `source_id` either, but they read data — each one
    // carries its own sources in `config`, so one widget owns a whole KPI
    // strip or a whole short list instead of a row of near-identical tiles.
    | 'stat_group' | 'progress' | 'list' | 'activity'
    // A control, not a reading: it publishes into the page's cross-filter bus
    // so every widget over the same table narrows together.
    | 'filter_bar'
    // The one container: holds other widgets in `config.panels`. Nesting is
    // capped at one level — see `TabPanelDef`.
    | 'tabs'
    // The one widget that writes: a button that runs a workflow. Everything
    // else on a page is a view of something; this is the page doing something.
    | 'action'
  /** Saved row height for the widget. Defaults to 'auto' (content-driven). */
  row_height?: 'auto' | 'short' | 'tall' | 'full'
  title: string
  source_id: string
  col_span: 1 | 2 | 3 | 4
  config?: WidgetConfig
  /** Legacy "hide the title bar" flag. Superseded by `config.chrome`, which
   *  defaults to 'none' — so a widget carrying this flag renders exactly as it
   *  always did and nothing new writes it. Kept only so old pages round-trip. */
  hide_title?: boolean
}

export interface CellDef {
  id: string
  widget?: WidgetDef
  /** Width in twelfths (1–12). Unset = an equal share of `row.columns`.
   *  Only consulted when at least one cell in the row sets it, so every layout
   *  saved before this existed keeps the original equal-slots grid — see
   *  `rowLayout()` in widgetPresentation. */
  span?: number
}

export interface RowDef {
  id: string
  columns: 1 | 2 | 3 | 4
  cells: CellDef[]
}

/** Width presets offered on the row toolbar, keyed by how many cells the row
 *  has, in twelfths. `spans: null` is "equal" — it clears the spans rather than
 *  writing 6/6, so the row drops back onto the original equal-slots grid.
 *
 *  Presets rather than a number input per cell: a row has to add up to 12, and
 *  asking an author to keep two boxes summing to a constant is a worse version
 *  of the same choice. 1- and 4-cell rows are omitted — there is no useful
 *  asymmetry in one box, and four unequal columns are slivers. */
const ROW_PRESETS: Record<number, { label: string; spans: number[] | null }[]> = {
  2: [
    { label: 'Equal', spans: null },
    { label: '⅔·⅓', spans: [8, 4] },
    { label: '⅓·⅔', spans: [4, 8] },
    { label: '¾·¼', spans: [9, 3] },
    { label: '¼·¾', spans: [3, 9] },
  ],
  3: [
    { label: 'Equal', spans: null },
    { label: '½·¼·¼', spans: [6, 3, 3] },
    { label: '¼·¼·½', spans: [3, 3, 6] },
  ],
}

export interface TabDef {
  id: string
  label: string
  rows: RowDef[]
  widgets?: WidgetDef[] // legacy field for backward compat
}

// ── Migration ────────────────────────────────────────────────────────────────

function migrateTab(tab: any): TabDef {
  if (tab.rows) return tab as TabDef
  const widgets: WidgetDef[] = tab.widgets ?? []
  return {
    id: tab.id,
    label: tab.label,
    rows: widgets.map((w: WidgetDef) => ({
      id: crypto.randomUUID(),
      columns: 1,
      cells: [{ id: crypto.randomUUID(), widget: w }],
    })),
  }
}

// ── Icon colors ───────────────────────────────────────────────────────────────

/** Widget types that can open a drill-down target.
 *
 *  A chart or kanban publishes a selection and carries it over as `?filters=`
 *  (`WidgetDrillButton`). A `count` tile has nothing to select, so the whole
 *  tile becomes the link and the target opens unfiltered
 *  (`useStaticDrillTarget`) — both renderers have always read these keys; the
 *  panel just never offered the control for a KPI. */
const DRILL_SOURCE_TYPES = new Set(['chart', 'kanban', 'count'])

/** Widget types whose rows/cards each stand for one record, and so can open a
 *  record page with `?record=<id>`. Separate from DRILL_SOURCE_TYPES: that is
 *  about selections, this is about a single row. */
const RECORD_TARGET_TYPES = new Set(['kanban', 'data_grid', 'list', 'activity'])

export const ICON_COLORS: { name: string; value: string }[] = [
  { name: 'Purple',  value: '#6C63FF' },
  { name: 'Blue',    value: '#3B82F6' },
  { name: 'Cyan',    value: '#06B6D4' },
  { name: 'Green',   value: '#10B981' },
  { name: 'Lime',    value: '#84CC16' },
  { name: 'Yellow',  value: '#F59E0B' },
  { name: 'Orange',  value: '#F97316' },
  { name: 'Red',     value: '#EF4444' },
  { name: 'Pink',    value: '#EC4899' },
  { name: 'Rose',    value: '#F43F5E' },
  { name: 'Slate',   value: '#64748B' },
  { name: 'White',   value: '#E8EAF0' },
]

// ── Icon picker ───────────────────────────────────────────────────────────────

export const PAGE_ICON_MAP: Record<string, LucideIcon> = {
  // Dashboards & layout
  LayoutDashboard, Layers, Grid2X2, Grid3X3, LayoutList, TableProperties, Rows3, Columns3,
  // Data & charts
  BarChart2, BarChart, LineChart, AreaChart, ScatterChart, PieChart, TrendingUp, TrendingDown,
  Activity, Sigma, Hash, Percent, Database, Table2, FileSpreadsheet, FileBarChart, FilePieChart,
  // Documents & files
  FileText, FileCheck, FileSearch, FileCode, FilePlus,
  Clipboard, ClipboardList, ClipboardCheck, NotepadText, BookOpen, Book, Library, GraduationCap,
  Folder, FolderOpen, FolderPlus, FolderKanban, Archive,
  // People & users
  User, UserCircle, UserCheck, UserPlus, Users, UsersRound, Contact, BadgeCheck, Smile,
  // Communication
  Bell, Mail, Inbox, Send, MessageSquare, MessageCircle, MessagesSquare, AtSign, Phone, PhoneCall,
  // Time & calendar
  Calendar, CalendarDays, CalendarClock, CalendarCheck, Clock, AlarmClock, Timer, Hourglass,
  // Navigation & maps
  Map, MapPin, Navigation, Compass, Route, Globe, Earth,
  // Transport
  Plane, Car, Truck, Bike, Train, Ship,
  // Commerce & finance
  ShoppingCart, Package, CreditCard, DollarSign, Wallet, Receipt, Coins, PiggyBank, BanknoteIcon,
  // Buildings & places
  Home, Building2, Building, Warehouse, Store, Hotel, Hospital, School, Landmark,
  // Tools & settings
  Settings2, Wrench, Hammer, Cog, Construction, HardHat, Factory,
  // Productivity
  Search, Filter, SlidersHorizontal, List, ListOrdered, ListChecks,
  KanbanSquare, Workflow, Target, Flag, Tag, Bookmark, Star,
  // Tech & code
  Code, Terminal, GitBranch, GitCommit, Bug, Server, HardDrive, Cpu, Monitor,
  Cloud, CloudUpload, CloudDownload, Wifi, Webhook, GitMerge, Share2, Network,
  // Security
  Lock, Unlock, Shield, ShieldCheck, Key, EyeIcon, EyeOff, Fingerprint,
  // Nature & misc
  Sun, Moon, Sunset, Leaf, TreePine, Flower2, Flame, Rocket, Lightbulb, Zap,
  // Media
  Image, ImagePlus, Video, Music, Mic, Camera, Aperture, Headphones, Speaker, Radio, Tv, Gamepad2, Puzzle,
  // Work & business
  Briefcase, Handshake, Trophy, Award, Heart, ThumbsUp,
  // Health
  Stethoscope, Pill, HeartPulse, Dumbbell,
  // Food
  ChefHat, UtensilsCrossed, Coffee, Wine, Apple,
  // Status
  AlertCircle, AlertTriangle, Info, CheckCircle, XCircle, HelpCircle, Link2,
}

function IconPicker({
  value, onChange, color, onColorChange, title = 'Change page icon',
}: {
  value: string | null
  onChange: (icon: string) => void
  color?: string | null
  onColorChange?: (color: string) => void
  title?: string
}) {
  const [open, setOpen] = useState(false)
  const [search, setSearch] = useState('')
  const CurrentIcon = (value && PAGE_ICON_MAP[value]) ? PAGE_ICON_MAP[value] : LayoutDashboard
  const iconStyle = color ? { color } : undefined

  const entries = Object.entries(PAGE_ICON_MAP).filter(([name]) =>
    !search || name.toLowerCase().includes(search.toLowerCase()),
  )

  return (
    <div className="relative">
      <button
        onClick={() => { setOpen((o) => !o); setSearch('') }}
        title={title}
        className={cn(
          'h-8 w-8 rounded-md flex items-center justify-center transition-colors border',
          open ? 'border-accent bg-accent/10' : 'border-border bg-surface hover:border-accent/50',
        )}
        style={color ? { color } : undefined}
      >
        <CurrentIcon className="h-4 w-4" />
      </button>

      {open && (
        <div className="absolute top-full left-0 mt-1 z-50 rounded-lg border border-border bg-surface-raised shadow-xl p-2 w-72">
          <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60 px-1 mb-2">Icon Color</p>
          <div className="flex items-center gap-1 mb-3">
            {ICON_COLORS.map(({ name, value: cval }) => (
              <button
                key={name}
                title={name}
                onClick={() => onColorChange?.(cval)}
                className={cn(
                  'h-5 w-5 rounded-full border-2 transition-transform hover:scale-110',
                  color === cval ? 'border-foreground scale-110' : 'border-transparent',
                )}
                style={{ backgroundColor: cval }}
              />
            ))}
          </div>
          <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60 px-1 mb-2">Page Icon</p>
          <input
            autoFocus
            type="text"
            placeholder="Search icons…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full h-7 px-2 mb-2 text-xs rounded-md border border-input bg-transparent text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
          />
          <div className="grid grid-cols-8 gap-1 max-h-52 overflow-y-auto pr-0.5">
            {entries.map(([name, Icon]) => (
              <button
                key={name}
                title={name}
                onClick={() => { onChange(name); setOpen(false); setSearch('') }}
                className={cn(
                  'h-8 w-8 rounded-md flex items-center justify-center transition-colors',
                  value === name ? 'bg-accent/20' : 'text-muted-foreground hover:bg-muted/50 hover:text-foreground',
                )}
                style={value === name ? iconStyle : undefined}
              >
                <Icon className="h-4 w-4" />
              </button>
            ))}
            {entries.length === 0 && (
              <p className="col-span-8 text-xs text-muted-foreground text-center py-4">No icons found</p>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

/** Widget types where a left/centre/right choice changes anything. */
const ALIGNABLE_WIDGET_TYPES = new Set(['count', 'text', 'image', 'link'])

/** One labelled `<select>` row in the widget config panel — the panel is a
 *  stack of these and they were being copy-pasted. */
function ConfigSelect({ label, value, onChange, options }: {
  label: string
  value: string
  onChange: (value: string) => void
  options: [string, string][]
}) {
  return (
    <div className="flex items-center gap-2">
      <label className="text-[11px] text-muted-foreground w-12 shrink-0">{label}</label>
      <div className="relative flex-1">
        <select
          value={value}
          onChange={e => onChange(e.target.value)}
          className="h-6 w-full text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none"
        >
          {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
      </div>
    </div>
  )
}

/** A row of ICON_COLORS swatches plus a "none" chip — the picker for
 *  `border_color` / `bg_color`. Deliberately the same palette `accent` uses, so
 *  a tile's border, fill and icon can be set to one colour and the AI builder
 *  has a single vocabulary of hexes to name. */
function ColorSwatchRow({ label, value, onChange }: {
  label: string
  value?: string
  onChange: (color: string | undefined) => void
}) {
  return (
    <div className="flex items-center gap-2">
      <label className="text-[11px] text-muted-foreground w-12 shrink-0">{label}</label>
      <div className="flex items-center gap-1 flex-wrap">
        <button
          title="None"
          onClick={() => onChange(undefined)}
          className={cn(
            'h-5 w-5 rounded-full border-2 border-dashed transition-transform hover:scale-110',
            value ? 'border-border' : 'border-foreground scale-110',
          )}
        />
        {ICON_COLORS.map(({ name, value: cval }) => (
          <button
            key={name}
            title={name}
            onClick={() => onChange(cval)}
            className={cn(
              'h-5 w-5 rounded-full border-2 transition-transform hover:scale-110',
              value === cval ? 'border-foreground scale-110' : 'border-transparent',
            )}
            style={{ backgroundColor: cval }}
          />
        ))}
      </div>
    </div>
  )
}

/**
 * `config.visible_to_roles` — which roles see this widget.
 *
 * The warning below is not decoration. This hides a widget from a page; it does
 * NOT stop the person from reading the same rows through the table, the API or
 * a saved view. Table, field and row permissions are the security boundary.
 * Without the sentence on screen, an author will reach for this as access
 * control and ship a page they believe is locked down.
 */
function RoleVisibilityRow({ cfg, roles, onUpdateWidget }: {
  cfg: WidgetConfig
  roles: { id: string; name: string }[]
  onUpdateWidget: (updates: Partial<WidgetDef>) => void
}) {
  const selected = cfg.visible_to_roles ?? []
  const toggle = (name: string) => {
    const next = selected.includes(name)
      ? selected.filter(r => r !== name)
      : [...selected, name]
    onUpdateWidget({ config: { ...cfg, visible_to_roles: next.length ? next : undefined } })
  }
  if (!roles.length) return null
  return (
    <div className="flex items-start gap-2">
      <label className="text-[11px] text-muted-foreground w-12 shrink-0 pt-1">Roles</label>
      <div className="flex-1 min-w-0">
        <div className="flex flex-wrap gap-1">
          <button
            onClick={() => onUpdateWidget({ config: { ...cfg, visible_to_roles: undefined } })}
            className={cn(
              'px-1.5 py-0.5 rounded text-[10px] border transition-colors',
              selected.length === 0
                ? 'border-primary text-primary bg-primary/10'
                : 'border-border text-muted-foreground hover:text-foreground',
            )}
          >
            Everyone
          </button>
          {roles.map(r => (
            <button
              key={r.id}
              onClick={() => toggle(r.name)}
              className={cn(
                'px-1.5 py-0.5 rounded text-[10px] border transition-colors',
                selected.includes(r.name)
                  ? 'border-primary text-primary bg-primary/10'
                  : 'border-border text-muted-foreground hover:text-foreground',
              )}
            >
              {r.name}
            </button>
          ))}
        </div>
        {selected.length > 0 && (
          <p className="text-[10px] text-muted-foreground mt-1 leading-snug">
            Hides the widget from other roles — it does <strong>not</strong> secure the data.
            Use table and field permissions for that.
          </p>
        )}
      </div>
    </div>
  )
}

/** Icon + accent colour for the widgets that can carry them (the stat tile,
 *  a text block). Reuses the page IconPicker, so widget icons come from the
 *  same curated PAGE_ICON_MAP / ICON_COLORS vocabulary as page and app icons —
 *  and so the AI builder can name an icon it already knows. */
function IconAccentRow({ cfg, onUpdateWidget }: {
  cfg: WidgetConfig
  onUpdateWidget: (patch: Partial<WidgetDef>) => void
}) {
  return (
    <div className="flex items-center gap-2">
      <label className="text-[11px] text-muted-foreground w-12 shrink-0">Icon</label>
      <IconPicker
        title="Widget icon"
        value={cfg.icon ?? null}
        onChange={icon => onUpdateWidget({ config: { ...cfg, icon } })}
        color={cfg.accent ?? null}
        onColorChange={accent => onUpdateWidget({ config: { ...cfg, accent } })}
      />
      {(cfg.icon || cfg.accent) && (
        <button
          onClick={() => onUpdateWidget({ config: { ...cfg, icon: undefined, accent: undefined } })}
          className="text-[11px] text-muted-foreground hover:text-destructive"
        >
          Clear
        </button>
      )}
    </div>
  )
}

// ── Editors for the composed widgets ─────────────────────────────────────────

const CONFIG_INPUT_CLASS =
  'h-6 flex-1 min-w-0 text-[11px] rounded border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring'
const CONFIG_SELECT_CLASS =
  'h-6 w-full text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none'

/** Pick a column by name from a table the user has already chosen. A name, not
 *  an id: the list/activity widgets read `record[name]` straight off the row,
 *  the same way the saved layout stores it. */
function FieldNameSelect({ label, orgId, tableId, value, onChange, placeholder = '— none —' }: {
  label: string
  orgId: string | undefined
  tableId: string | undefined
  value: string | undefined
  onChange: (name: string | undefined) => void
  placeholder?: string
}) {
  const { data: table } = useQuery({
    queryKey: ['table', tableId],
    queryFn: () => tablesApi.get(orgId!, tableId!),
    enabled: !!orgId && !!tableId,
    staleTime: 300_000,
  })
  return (
    <div className="flex items-center gap-2">
      <label className="text-[11px] text-muted-foreground w-12 shrink-0">{label}</label>
      <div className="relative flex-1">
        <select
          value={value ?? ''}
          onChange={e => onChange(e.target.value || undefined)}
          className={CONFIG_SELECT_CLASS}
        >
          <option value="">{placeholder}</option>
          {(table?.fields ?? []).map(f => (
            <option key={f.id} value={f.name}>{f.label || f.name}</option>
          ))}
        </select>
        <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
      </div>
    </div>
  )
}

/** The repeater behind `stat_group` and `progress`: both are a list of the
 *  same `StatDef`, and the only difference in the editor is that a progress
 *  bar also asks for the target it is measured against. */
function StatListEditor({ items, kind, tables, views, onChange }: {
  items: StatDef[]
  kind: 'stat_group' | 'progress'
  tables: { id: string; name: string; display_name?: string | null }[]
  views: ViewRecord[]
  onChange: (items: StatDef[]) => void
}) {
  const patch = (i: number, updates: Partial<StatDef>) =>
    onChange(items.map((s, j) => (j === i ? { ...s, ...updates } : s)))

  return (
    <div className="space-y-2">
      {items.map((stat, i) => (
        <div key={i} className="space-y-1.5 rounded border border-border/60 p-2">
          <div className="flex items-center gap-2">
            <input
              type="text"
              value={stat.label}
              onChange={e => patch(i, { label: e.target.value })}
              placeholder="Label"
              className={CONFIG_INPUT_CLASS}
            />
            <button
              onClick={() => onChange(items.filter((_, j) => j !== i))}
              className="text-[11px] text-muted-foreground hover:text-destructive shrink-0"
              title="Remove"
            >
              <Trash2 className="h-3 w-3" />
            </button>
          </div>
          <ConfigSelect
            label="From"
            value={stat.source_type ?? 'table'}
            onChange={v => patch(i, { source_type: v as StatDef['source_type'], table_id: undefined, view_id: undefined })}
            options={[['table', 'Table'], ['view', 'View']]}
          />
          {(stat.source_type ?? 'table') === 'table' ? (
            <ConfigSelect
              label="Table"
              value={stat.table_id ?? ''}
              onChange={v => patch(i, { table_id: v || undefined })}
              options={[['', '— none —'], ...tables.map(t => [t.id, t.display_name || t.name] as [string, string])]}
            />
          ) : (
            <ConfigSelect
              label="View"
              value={stat.view_id ?? ''}
              onChange={v => patch(i, { view_id: v || undefined })}
              options={[['', '— none —'], ...views.map(v => [v.id, v.name] as [string, string])]}
            />
          )}
          <div className="flex items-center gap-2">
            <label className="text-[11px] text-muted-foreground w-12 shrink-0">
              {kind === 'progress' ? 'Value' : 'Fixed'}
            </label>
            <input
              type="number"
              value={stat.value ?? ''}
              onChange={e => patch(i, { value: e.target.value === '' ? undefined : Number(e.target.value) })}
              placeholder="Counted from the source"
              className={CONFIG_INPUT_CLASS}
            />
          </div>
          {kind === 'progress' && (
            <div className="flex items-center gap-2">
              <label className="text-[11px] text-muted-foreground w-12 shrink-0">Target</label>
              <input
                type="number"
                value={stat.target ?? ''}
                onChange={e => patch(i, { target: e.target.value === '' ? undefined : Number(e.target.value) })}
                placeholder="Goal"
                className={CONFIG_INPUT_CLASS}
              />
            </div>
          )}
          <ConfigSelect
            label="Format"
            value={stat.format ?? 'number'}
            onChange={v => patch(i, { format: v as StatDef['format'] })}
            options={[['number', '1,234'], ['compact', '1.2K'], ['currency', '$1,234.00'], ['percent', '1,234%']]}
          />
          <ColorSwatchRow label="Colour" value={stat.accent} onChange={accent => patch(i, { accent })} />
        </div>
      ))}
      <button
        onClick={() => onChange([...items, { label: kind === 'progress' ? 'Goal' : 'Metric', source_type: 'table' }])}
        className="flex items-center gap-1 text-[11px] text-primary hover:underline"
      >
        <Plus className="h-3 w-3" /> Add {kind === 'progress' ? 'goal' : 'metric'}
      </button>
    </div>
  )
}

/** Source + display fields for `list` and `activity` — both read one table and
 *  differ only in how the rows are drawn. */
function ListSourceEditor({ cfg, kind, tables, orgId, onUpdateWidget }: {
  cfg: WidgetConfig
  kind: 'list' | 'activity'
  tables: { id: string; name: string; display_name?: string | null }[]
  orgId: string | undefined
  onUpdateWidget: (patch: Partial<WidgetDef>) => void
}) {
  const set = (updates: Partial<WidgetConfig>) => onUpdateWidget({ config: { ...cfg, ...updates } })
  return (
    <>
      <ConfigSelect
        label="Table"
        value={cfg.list_table_id ?? ''}
        onChange={v => set({ list_table_id: v || undefined, list_title_field: undefined, list_meta_field: undefined, list_badge_field: undefined, list_date_field: undefined })}
        options={[['', '— select —'], ...tables.map(t => [t.id, t.display_name || t.name] as [string, string])]}
      />
      <FieldNameSelect label="Title" orgId={orgId} tableId={cfg.list_table_id} value={cfg.list_title_field} onChange={v => set({ list_title_field: v })} />
      <FieldNameSelect label="Detail" orgId={orgId} tableId={cfg.list_table_id} value={cfg.list_meta_field} onChange={v => set({ list_meta_field: v })} />
      {kind === 'list' && (
        <FieldNameSelect label="Badge" orgId={orgId} tableId={cfg.list_table_id} value={cfg.list_badge_field} onChange={v => set({ list_badge_field: v })} />
      )}
      <FieldNameSelect
        label="Date"
        orgId={orgId}
        tableId={cfg.list_table_id}
        value={cfg.list_date_field}
        onChange={v => set({ list_date_field: v })}
        placeholder={kind === 'activity' ? '— required —' : '— none —'}
      />
      <ConfigSelect
        label="Order"
        value={cfg.list_sort_dir ?? 'desc'}
        onChange={v => set({ list_sort_dir: v as 'asc' | 'desc' })}
        options={[['desc', 'Newest first'], ['asc', 'Oldest first']]}
      />
      <div className="flex items-center gap-2">
        <label className="text-[11px] text-muted-foreground w-12 shrink-0">Rows</label>
        <input
          type="number"
          min={1}
          max={25}
          value={cfg.list_limit ?? 5}
          onChange={e => set({ list_limit: Math.min(Math.max(Number(e.target.value) || 5, 1), 25) })}
          className={CONFIG_INPUT_CLASS}
        />
      </div>
    </>
  )
}

/** Source + exposed columns for `filter_bar`. The column list is a checklist
 *  rather than a repeater because order barely matters and the whole point is
 *  to pick a handful off one table.
 *
 *  Leaving every box unticked is a valid, and usually the right, answer: the
 *  renderer then offers the table's closed-set and date columns itself, so the
 *  bar keeps working when a field is added later. */
function FilterBarSourceEditor({ cfg, tables, orgId, onUpdateWidget }: {
  cfg: WidgetConfig
  tables: { id: string; name: string; display_name?: string | null }[]
  orgId: string | undefined
  onUpdateWidget: (patch: Partial<WidgetDef>) => void
}) {
  const set = (updates: Partial<WidgetConfig>) => onUpdateWidget({ config: { ...cfg, ...updates } })
  const { data: table } = useQuery({
    queryKey: ['table', cfg.filter_table_id],
    queryFn: () => tablesApi.get(orgId!, cfg.filter_table_id!),
    enabled: !!orgId && !!cfg.filter_table_id,
    staleTime: 300_000,
  })
  const picked = cfg.filter_fields ?? []
  const toggle = (name: string) => {
    const next = picked.includes(name) ? picked.filter(n => n !== name) : [...picked, name]
    set({ filter_fields: next.length ? next : undefined })
  }
  return (
    <>
      <ConfigSelect
        label="Table"
        value={cfg.filter_table_id ?? ''}
        onChange={v => set({ filter_table_id: v || undefined, filter_fields: undefined })}
        options={[['', '— select —'], ...tables.map(t => [t.id, t.display_name || t.name] as [string, string])]}
      />
      {!!cfg.filter_table_id && (
        <div className="space-y-1">
          <p className="text-[11px] text-muted-foreground">
            Columns {picked.length === 0 && <span className="text-muted-foreground/70">(auto)</span>}
          </p>
          <div className="max-h-40 overflow-y-auto rounded border border-border p-1">
            {(table?.fields ?? []).filter(f => !f.is_system).map(f => (
              <label key={f.id} className="flex items-center gap-2 px-1 py-0.5 text-[11px] text-foreground cursor-pointer hover:bg-muted/50 rounded">
                <input
                  type="checkbox"
                  checked={picked.includes(f.name)}
                  onChange={() => toggle(f.name)}
                  className="h-3 w-3 accent-primary"
                />
                <span className="truncate">{f.label || f.name}</span>
              </label>
            ))}
          </div>
        </div>
      )}
    </>
  )
}

// ── Tab label editor ─────────────────────────────────────────────────────────

function AgentPickerSection({
  orgId,
  appId,
  pendingWidget,
  onPick,
}: {
  orgId: string
  appId: string
  pendingWidget: Partial<WidgetDef> | null
  onPick: (agent: { id: string; name: string }) => void
}) {
  const { data: agents = [] } = useQuery({
    queryKey: ['agents', orgId, appId],
    queryFn: () => agentsApi.list(orgId, appId),
    enabled: !!orgId && !!appId,
  })
  if (agents.length === 0) return null
  return (
    <div>
      <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
        Agents
      </p>
      <div className="space-y-1.5">
        {agents.map((a) => (
          <button
            key={a.id}
            onClick={() => onPick({ id: a.id, name: a.name })}
            className={cn(
              'w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
              pendingWidget?.source_id === a.id && pendingWidget?.type === 'agent'
                ? 'border-primary bg-primary/10'
                : 'border-border hover:border-primary/50 hover:bg-primary/5',
            )}
          >
            <span className="flex items-center gap-2 min-w-0">
              <Sparkles className="h-3.5 w-3.5 text-primary shrink-0" />
              <span className="truncate text-foreground">{a.name}</span>
            </span>
            <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-primary shrink-0" />
          </button>
        ))}
      </div>
    </div>
  )
}


// Wraps one tab so it can be dragged to reorder. The grip (passed to children
// as `handle`) is the drag handle; clicking the rest of the tab still switches
// to it, and the inline rename / remove controls keep working.
function SortableTab({
  id,
  className,
  onClick,
  children,
}: {
  id: string
  className?: string
  onClick?: () => void
  children: (handle: { attributes: DraggableAttributes; listeners: DraggableSyntheticListeners }) => ReactNode
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id })
  const style: CSSProperties = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : undefined,
    zIndex: isDragging ? 10 : undefined,
  }
  return (
    <div ref={setNodeRef} style={style} className={className} onClick={onClick}>
      {children({ attributes, listeners })}
    </div>
  )
}

function TabLabelInput({
  label,
  onStopEdit,
  onSave,
}: {
  label: string
  onStopEdit: () => void
  onSave: (newLabel: string) => void
}) {
  const [value, setValue] = useState(label)

  const commit = () => {
    const trimmed = value.trim()
    if (trimmed) onSave(trimmed)
    onStopEdit()
  }

  return (
    <span className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
      <input
        className="text-xs border border-border rounded px-1.5 py-0.5 bg-background text-foreground w-24 focus:outline-none focus:ring-1 focus:ring-ring"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') commit()
          if (e.key === 'Escape') onStopEdit()
        }}
        autoFocus
      />
      <button onMouseDown={(e) => e.preventDefault()} onClick={commit} className="text-success">
        <Check className="h-3 w-3" />
      </button>
      <button onMouseDown={(e) => e.preventDefault()} onClick={onStopEdit} className="text-muted-foreground">
        <X className="h-3 w-3" />
      </button>
    </span>
  )
}

function TabLabelEditor({
  label,
  editing,
  onStartEdit,
  onStopEdit,
  onSave,
}: {
  label: string
  editing: boolean
  onStartEdit: () => void
  onStopEdit: () => void
  onSave: (newLabel: string) => void
}) {
  if (editing) {
    return <TabLabelInput label={label} onStopEdit={onStopEdit} onSave={onSave} />
  }
  return (
    <span className="flex items-center gap-1 group">
      <span>{label}</span>
      <button
        onClick={(e) => { e.stopPropagation(); onStartEdit() }}
        title="Rename tab"
        aria-label={`Rename ${label}`}
      >
        <Pencil className="h-3 w-3 opacity-0 group-hover:opacity-50 transition-opacity" />
      </button>
    </span>
  )
}

// ── PendingWidget type ────────────────────────────────────────────────────────

interface PendingWidget {
  type: WidgetDef['type']
  source_id: string
  title: string
  config?: WidgetConfig
}

// ── BuilderCell component ─────────────────────────────────────────────────────

function BuilderCell({
  rowId, cell, spanClass, pendingWidget, onPlace, onClear, onUpdateWidget,
  draggingCellId, onDragStart, onDrop, onDragEnd, onDragEnter, onDragLeave, isDropTarget,
  tables, views, dashboards, dataGrids, workflows, roles, orgId,
}: {
  rowId: string
  cell: CellDef
  /** Grid column class for this cell in an asymmetric row; '' when the row is
   *  N equal slots. */
  spanClass: string
  pendingWidget: PendingWidget | null
  onPlace: () => void
  onClear: () => void
  onUpdateWidget: (updates: Partial<WidgetDef>) => void
  draggingCellId: string | null
  onDragStart: () => void
  onDrop: () => void
  onDragEnd: () => void
  onDragEnter: () => void
  onDragLeave: () => void
  isDropTarget: boolean
  tables: { id: string; name: string; display_name?: string | null }[]
  views: ViewRecord[]
  dashboards: Dashboard[]
  dataGrids: { id: string; name: string }[]
  workflows: { id: string; name: string }[]
  roles: { id: string; name: string }[]
  orgId: string | undefined
}) {
  const [showConfig, setShowConfig] = useState(false)
  const cfg = cell.widget?.config ?? {}
  const isDragging = draggingCellId === cell.id

  const handleCellClick = () => {
    if (pendingWidget && !cell.widget) onPlace()
  }

  return (
    <div
      className={cn(
        'rounded-lg border-2 border-dashed min-h-[80px] transition-colors relative',
        spanClass,
        cell.widget
          ? 'border-border bg-surface border-solid'
          : isDropTarget
            ? 'border-primary bg-primary/10'
            : pendingWidget
              ? 'border-primary/50 bg-primary/5 cursor-pointer hover:border-primary hover:bg-primary/10'
              : 'border-border/40 bg-muted/10',
        isDragging && 'opacity-40',
      )}
      onClick={handleCellClick}
      onDragOver={(e) => { e.preventDefault(); onDragEnter() }}
      onDragEnter={(e) => { e.preventDefault(); onDragEnter() }}
      onDragLeave={onDragLeave}
      onDrop={(e) => { e.preventDefault(); onDrop() }}
    >
      {!cell.widget ? (
        <div className="flex items-center justify-center h-full min-h-[80px]">
          {pendingWidget ? (
            <span className="text-xs text-primary/70">Click to place</span>
          ) : (
            <span className="text-xs text-muted-foreground/40">Empty</span>
          )}
        </div>
      ) : (
        <div>
          {/* Widget header */}
          <div
            className="flex items-center gap-2 px-3 py-2 border-b border-border"
            draggable
            onDragStart={(e) => { e.stopPropagation(); onDragStart() }}
            onDragEnd={onDragEnd}
          >
            {cell.widget.type === 'form' ? <FileText className="h-3.5 w-3.5 text-info shrink-0" />
              : cell.widget.type === 'table' ? <Table2 className="h-3.5 w-3.5 text-success shrink-0" />
              : cell.widget.type === 'kanban' ? <KanbanSquare className="h-3.5 w-3.5 text-warning shrink-0" />
              : cell.widget.type === 'schedule' ? <CalendarDays className="h-3.5 w-3.5 text-info shrink-0" />
              : cell.widget.type === 'chart' ? <BarChart2 className="h-3.5 w-3.5 text-accent shrink-0" />
              : cell.widget.type === 'map' ? <Map className="h-3.5 w-3.5 text-info shrink-0" />
              : cell.widget.type === 'timesheet' ? <Clock className="h-3.5 w-3.5 text-info shrink-0" />
              : cell.widget.type === 'link' ? <Link2 className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'count' ? <Hash className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'agent' ? <Sparkles className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'section' ? <Layers className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'text' ? <Type className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'divider' ? <Minus className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'spacer' ? <StretchVertical className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'image' ? <Image className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'rich_text' ? <AlignLeft className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'stat_group' ? <LayoutGrid className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'progress' ? <Target className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'list' ? <List className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'activity' ? <Clock className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'filter_bar' ? <Filter className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'tabs' ? <Layers className="h-3.5 w-3.5 text-primary shrink-0" />
              : cell.widget.type === 'action' ? <Play className="h-3.5 w-3.5 text-primary shrink-0" />
              : <BarChart2 className="h-3.5 w-3.5 text-accent shrink-0" />
            }
            <span className="text-xs font-medium text-foreground truncate flex-1">
              {/* An action carries no title — its label is on the button face —
                  so name it by that label rather than showing a blank row. */}
              {cell.widget.title || (cell.widget.type === 'action' ? (cfg.button_label || 'Run workflow') : '')}
            </span>
            <button
              onClick={() => setShowConfig(v => !v)}
              className={cn('p-0.5 rounded shrink-0', showConfig ? 'text-primary' : 'text-muted-foreground/40 hover:text-muted-foreground')}
            >
              <Settings2 className="h-3 w-3" />
            </button>
            <button
              onClick={onClear}
              className="p-0.5 rounded text-muted-foreground/30 hover:text-destructive shrink-0"
            >
              <Trash2 className="h-3 w-3" />
            </button>
          </div>

          {/* Config panel */}
          {showConfig && (
            <div className="px-3 py-2 space-y-2 bg-muted/20">
              {/* Height — hidden for the self-sized types (a KPI tile, text, a
                  divider), which ignore the preset at render time. Offering a
                  fixed height for one of those would promise a size the page
                  never gives it.

                  Short and Tall are exact heights whose content scrolls, so
                  they make a widget SMALLER as readily as bigger. Auto leaves
                  the widget to size itself; Full grows it into the page. */}
              {canSize(cell.widget.type) && (
                <div className="flex items-center gap-2">
                  <label className="text-[11px] text-muted-foreground w-12 shrink-0">Height</label>
                  <div className="relative flex-1">
                    <select
                      value={cell.widget.row_height ?? 'auto'}
                      onChange={e => onUpdateWidget({ row_height: e.target.value as 'auto' | 'short' | 'tall' | 'full' })}
                      className="h-6 w-full text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none"
                    >
                      <option value="auto">Auto (content)</option>
                      <option value="short">Short — 320px, scrolls</option>
                      <option value="tall">Tall — 640px, scrolls</option>
                      <option value="full">Full page</option>
                    </select>
                    <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                  </div>
                </div>
              )}

              {/* Appearance — common to every widget type. Widgets are
                  frameless by default; these opt back into chrome or adjust
                  spacing. Resolved in components/dashboards/widgetPresentation. */}
              {canChrome(cell.widget.type) && (
                <ConfigSelect
                  label="Title"
                  /* Resolved, not raw: charts and boards are chromed by
                     default, so `cfg.chrome ?? 'none'` would say "Hidden"
                     about a widget the page renders with a title. */
                  value={widgetChrome(cell.widget)}
                  onChange={v => onUpdateWidget({ config: { ...cfg, chrome: v as 'none' | 'header' } })}
                  options={[['none', 'Hidden'], ['header', 'Show above widget']]}
                />
              )}
              {/* Frame is NOT gated on canChrome. A count tile can't carry a
                  title bar but is exactly the widget people most want framed,
                  and hiding this control was why metric tiles had no way to
                  get a border at all. */}
              <ConfigSelect
                label="Frame"
                /* Resolved, for the same reason as Title above: visualisations
                   and KPI tiles sit on a card by default, so `cfg.frame ??
                   'none'` would report "None (flat)" about a widget the page
                   renders in a box. */
                value={widgetFrame(cell.widget)}
                onChange={v => onUpdateWidget({ config: { ...cfg, frame: v as WidgetConfig['frame'] } })}
                options={[['none', 'None (flat)'], ['card', 'Card'], ['outline', 'Outline only'], ['filled', 'Filled']]}
              />
              <ColorSwatchRow
                label="Border"
                value={cfg.border_color}
                onChange={border_color => onUpdateWidget({ config: { ...cfg, border_color } })}
              />
              <ColorSwatchRow
                label="Fill"
                value={cfg.bg_color}
                onChange={bg_color => onUpdateWidget({ config: { ...cfg, bg_color } })}
              />
              <ConfigSelect
                label="Pad"
                value={cfg.pad ?? ''}
                onChange={v => onUpdateWidget({ config: { ...cfg, pad: (v || undefined) as WidgetConfig['pad'] } })}
                options={[['', 'Default'], ['none', 'None'], ['sm', 'Small'], ['md', 'Medium'], ['lg', 'Large']]}
              />
              {ALIGNABLE_WIDGET_TYPES.has(cell.widget.type) && (
                <ConfigSelect
                  label="Align"
                  value={cfg.align ?? (cell.widget.type === 'count' ? 'center' : 'left')}
                  onChange={v => onUpdateWidget({ config: { ...cfg, align: v as WidgetConfig['align'] } })}
                  options={[['left', 'Left'], ['center', 'Center'], ['right', 'Right']]}
                />
              )}

              {/* Who sees it, and how often it re-reads. Both common to every
                  widget type, so they sit with the appearance keys. */}
              <RoleVisibilityRow cfg={cfg} roles={roles} onUpdateWidget={onUpdateWidget} />
              <div className="flex items-center gap-2">
                <label className="text-[11px] text-muted-foreground w-12 shrink-0">Refresh</label>
                <input
                  type="number"
                  min={MIN_REFRESH_SECONDS}
                  step={5}
                  value={cfg.refresh_seconds ?? ''}
                  onChange={e => {
                    const n = Number(e.target.value)
                    onUpdateWidget({ config: { ...cfg, refresh_seconds: Number.isFinite(n) && n > 0 ? n : undefined } })
                  }}
                  placeholder={`Off — seconds, min ${MIN_REFRESH_SECONDS}`}
                  className="h-6 flex-1 text-[11px] rounded border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                />
              </div>

              {/* text widget */}
              {cell.widget.type === 'text' && (
                <>
                  <ConfigSelect
                    label="Style"
                    value={cfg.text_variant ?? 'body'}
                    onChange={v => onUpdateWidget({ config: { ...cfg, text_variant: v as WidgetConfig['text_variant'] } })}
                    options={[['title', 'Page title'], ['heading', 'Heading'], ['subheading', 'Subheading'], ['body', 'Body'], ['caption', 'Caption']]}
                  />
                  <div className="flex items-start gap-2">
                    <label className="text-[11px] text-muted-foreground w-12 shrink-0 pt-1">Text</label>
                    <textarea
                      value={cfg.text ?? ''}
                      onChange={e => onUpdateWidget({ config: { ...cfg, text: e.target.value } })}
                      rows={3}
                      placeholder="Plain text. Leave a blank line to start a new paragraph."
                      className="flex-1 text-[11px] rounded border border-input bg-input text-foreground px-2 py-1 focus:outline-none focus:ring-1 focus:ring-ring"
                    />
                  </div>
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-muted-foreground w-12 shrink-0">Sub</label>
                    <input
                      type="text"
                      value={cfg.text_secondary ?? ''}
                      onChange={e => onUpdateWidget({ config: { ...cfg, text_secondary: e.target.value || undefined } })}
                      placeholder="Optional subtitle"
                      className="h-6 flex-1 text-[11px] rounded border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                    />
                  </div>
                  <IconAccentRow cfg={cfg} onUpdateWidget={onUpdateWidget} />
                </>
              )}

              {/* image widget */}
              {cell.widget.type === 'image' && (
                <>
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-muted-foreground w-12 shrink-0">URL</label>
                    <input
                      type="text"
                      value={cfg.image_url ?? ''}
                      onChange={e => onUpdateWidget({ config: { ...cfg, image_url: e.target.value } })}
                      placeholder="https://…"
                      className="h-6 flex-1 text-[11px] rounded border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                    />
                  </div>
                  <ConfigSelect
                    label="Fit"
                    value={cfg.image_fit ?? 'contain'}
                    onChange={v => onUpdateWidget({ config: { ...cfg, image_fit: v as 'contain' | 'cover' } })}
                    options={[['contain', 'Fit inside'], ['cover', 'Fill width']]}
                  />
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-muted-foreground w-12 shrink-0">Px high</label>
                    <input
                      type="number"
                      min={40}
                      value={cfg.image_height ?? 160}
                      onChange={e => onUpdateWidget({ config: { ...cfg, image_height: Number(e.target.value) || undefined } })}
                      className="h-6 flex-1 text-[11px] rounded border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                    />
                  </div>
                  <label className="flex items-center gap-2 text-[11px] text-muted-foreground">
                    <input
                      type="checkbox"
                      checked={cfg.image_rounded ?? false}
                      onChange={e => onUpdateWidget({ config: { ...cfg, image_rounded: e.target.checked || undefined } })}
                    />
                    Rounded corners
                  </label>
                </>
              )}

              {/* divider widget — the title doubles as the rule's label */}
              {cell.widget.type === 'divider' && (
                <div className="flex items-center gap-2">
                  <label className="text-[11px] text-muted-foreground w-12 shrink-0">Label</label>
                  <input
                    type="text"
                    value={cell.widget.title}
                    onChange={e => onUpdateWidget({ title: e.target.value })}
                    placeholder="Optional"
                    className="h-6 flex-1 text-[11px] rounded border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                  />
                </div>
              )}

              {/* count widget */}
              {cell.widget.type === 'count' && (
                <>
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-muted-foreground w-12 shrink-0">Label</label>
                    <input
                      type="text"
                      value={cell.widget.title}
                      onChange={e => onUpdateWidget({ title: e.target.value })}
                      className="h-6 flex-1 text-[11px] rounded border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                    />
                  </div>
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-muted-foreground w-12 shrink-0">Source</label>
                    <div className="relative flex-1">
                      <select
                        value={cfg.count_source_type ?? 'table'}
                        onChange={e => onUpdateWidget({ config: { ...cfg, count_source_type: e.target.value as 'table' | 'view', count_table_id: undefined, count_view_id: undefined } })}
                        className="h-6 w-full text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none"
                      >
                        <option value="table">Table</option>
                        <option value="view">View</option>
                      </select>
                      <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                    </div>
                  </div>
                  {(cfg.count_source_type ?? 'table') === 'table' ? (
                    <div className="flex items-center gap-2">
                      <label className="text-[11px] text-muted-foreground w-12 shrink-0">Table</label>
                      <div className="relative flex-1">
                        <select
                          value={cfg.count_table_id ?? ''}
                          onChange={e => onUpdateWidget({ config: { ...cfg, count_table_id: e.target.value } })}
                          className="h-6 w-full text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none"
                        >
                          <option value="">— select —</option>
                          {tables.map(t => <option key={t.id} value={t.id}>{t.display_name || t.name}</option>)}
                        </select>
                        <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                      </div>
                    </div>
                  ) : (
                    <div className="flex items-center gap-2">
                      <label className="text-[11px] text-muted-foreground w-12 shrink-0">View</label>
                      <div className="relative flex-1">
                        <select
                          value={cfg.count_view_id ?? ''}
                          onChange={e => onUpdateWidget({ config: { ...cfg, count_view_id: e.target.value } })}
                          className="h-6 w-full text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none"
                        >
                          <option value="">— select —</option>
                          {views.map(v => <option key={v.id} value={v.id}>{v.name}</option>)}
                        </select>
                        <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                      </div>
                    </div>
                  )}
                  <ConfigSelect
                    label="Size"
                    value={cfg.stat_size ?? 'lg'}
                    onChange={v => onUpdateWidget({ config: { ...cfg, stat_size: v as WidgetConfig['stat_size'] } })}
                    options={[['sm', 'Small'], ['md', 'Medium'], ['lg', 'Large']]}
                  />
                  <ConfigSelect
                    label="Format"
                    value={cfg.stat_format ?? 'number'}
                    onChange={v => onUpdateWidget({ config: { ...cfg, stat_format: v as WidgetConfig['stat_format'] } })}
                    options={[['number', '1,234'], ['compact', '1.2K'], ['currency', '$1,234.00'], ['percent', '1,234%']]}
                  />
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-muted-foreground w-12 shrink-0">Caption</label>
                    <input
                      type="text"
                      value={cfg.stat_caption ?? ''}
                      onChange={e => onUpdateWidget({ config: { ...cfg, stat_caption: e.target.value || undefined } })}
                      placeholder="Optional line under the label"
                      className="h-6 flex-1 text-[11px] rounded border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                    />
                  </div>
                  <ConfigSelect
                    label="Trend"
                    /* The computed delta, as against `stat_caption` above,
                       which can only claim one. */
                    value={cfg.delta_period ?? 'month'}
                    onChange={v => onUpdateWidget({ config: { ...cfg, delta_period: v as DeltaPeriod } })}
                    options={[['week', 'vs. last week'], ['month', 'vs. last month'], ['quarter', 'vs. last quarter'], ['year', 'vs. last year']]}
                  />
                  <FieldNameSelect
                    label="Over"
                    orgId={orgId}
                    tableId={cfg.count_table_id}
                    value={cfg.delta_date_field}
                    onChange={v => onUpdateWidget({ config: { ...cfg, delta_date_field: v } })}
                    placeholder="— no trend —"
                  />
                  <IconAccentRow cfg={cfg} onUpdateWidget={onUpdateWidget} />
                </>
              )}

              {/* stat_group / progress — a list of the same StatDef */}
              {(cell.widget.type === 'stat_group' || cell.widget.type === 'progress') && (
                <StatListEditor
                  kind={cell.widget.type}
                  items={(cell.widget.type === 'stat_group' ? cfg.stats : cfg.progress_items) ?? []}
                  tables={tables}
                  views={views}
                  onChange={items => onUpdateWidget({
                    config: cell.widget?.type === 'stat_group'
                      ? { ...cfg, stats: items }
                      : { ...cfg, progress_items: items },
                  })}
                />
              )}

              {/* list / activity */}
              {(cell.widget.type === 'list' || cell.widget.type === 'activity') && (
                <ListSourceEditor
                  cfg={cfg}
                  kind={cell.widget.type}
                  tables={tables}
                  orgId={orgId}
                  onUpdateWidget={onUpdateWidget}
                />
              )}

              {/* filter_bar — the table it filters and which columns to expose */}
              {cell.widget.type === 'filter_bar' && (
                <FilterBarSourceEditor
                  cfg={cfg}
                  tables={tables}
                  orgId={orgId}
                  onUpdateWidget={onUpdateWidget}
                />
              )}

              {/* tabs — read-only. Panels are authored by the AI builder; the
                  page builder can move, resize and retitle the container but
                  not restructure what is inside it. A half-built panel editor
                  (rename a panel, but no way to move a widget into one) would
                  be a worse answer than showing what is there. */}
              {cell.widget.type === 'tabs' && (
                <div className="space-y-1 text-[11px] text-muted-foreground">
                  {(cfg.panels ?? []).length === 0 ? (
                    <p className="italic">No panels. Ask the AI builder to add some.</p>
                  ) : (
                    (cfg.panels ?? []).map(panel => (
                      <div key={panel.id} className="flex items-center justify-between gap-2">
                        <span className="text-foreground truncate">{panel.label}</span>
                        <span className="shrink-0">
                          {panel.widgets.length} widget{panel.widgets.length === 1 ? '' : 's'}
                        </span>
                      </div>
                    ))
                  )}
                </div>
              )}

              {/* rich_text — Markdown-ish source, rendered as elements */}
              {cell.widget.type === 'rich_text' && (
                <textarea
                  value={cfg.rich_text ?? ''}
                  onChange={e => onUpdateWidget({ config: { ...cfg, rich_text: e.target.value } })}
                  rows={6}
                  placeholder={'## Heading\nA paragraph with **bold** and a [link](https://example.com).\n- a bullet'}
                  className="w-full text-[11px] rounded border border-input bg-input text-foreground p-2 font-mono focus:outline-none focus:ring-1 focus:ring-ring"
                />
              )}

              {/* link widget config */}
              {cell.widget.type === 'link' && (
                <>
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-muted-foreground w-12 shrink-0">Link to</label>
                    <div className="relative">
                      <select
                        value={cfg.link_type ?? 'page'}
                        onChange={e => onUpdateWidget({ config: { ...cfg, link_type: e.target.value as 'page' | 'url' | 'back' } })}
                        className="h-6 text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none"
                      >
                        <option value="page">Page in app</option>
                        <option value="back">Back</option>
                        <option value="url">External URL</option>
                      </select>
                      <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                    </div>
                  </div>
                  {(cfg.link_type ?? 'page') !== 'url' ? (
                    <div className="flex items-center gap-2">
                      <label
                        className="text-[11px] text-muted-foreground w-12 shrink-0"
                        title={cfg.link_type === 'back' ? 'Where Back goes when there is no history, e.g. a shared link' : undefined}
                      >
                        {cfg.link_type === 'back' ? 'Else' : 'Page'}
                      </label>
                      <div className="relative flex-1">
                        <select
                          value={cfg.target_dashboard_id ?? ''}
                          onChange={e => onUpdateWidget({ config: { ...cfg, target_dashboard_id: e.target.value } })}
                          className="h-6 w-full text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none"
                        >
                          <option value="">{cfg.link_type === 'back' ? '— home page —' : '— select —'}</option>
                          {dashboards.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
                        </select>
                        <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                      </div>
                    </div>
                  ) : (
                    <div className="flex items-center gap-2">
                      <label className="text-[11px] text-muted-foreground w-12 shrink-0">URL</label>
                      <input
                        type="url"
                        value={cfg.target_url ?? ''}
                        onChange={e => onUpdateWidget({ config: { ...cfg, target_url: e.target.value } })}
                        className="h-6 flex-1 text-[11px] rounded border border-input bg-input text-foreground px-2 focus:outline-none"
                      />
                    </div>
                  )}
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-muted-foreground w-12 shrink-0">Label</label>
                    <input
                      type="text"
                      value={cfg.button_label ?? ''}
                      onChange={e => onUpdateWidget({ config: { ...cfg, button_label: e.target.value } })}
                      className="h-6 w-24 text-[11px] rounded border border-input bg-input text-foreground px-2 focus:outline-none"
                    />
                  </div>
                </>
              )}
              {/* action widget config — the one widget that writes */}
              {cell.widget.type === 'action' && (
                <>
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-muted-foreground w-12 shrink-0">Runs</label>
                    <div className="relative flex-1">
                      <select
                        value={cfg.workflow_id ?? ''}
                        onChange={e => onUpdateWidget({ config: { ...cfg, workflow_id: e.target.value || undefined } })}
                        className="h-6 w-full text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none"
                      >
                        <option value="">— select a workflow —</option>
                        {workflows.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}
                      </select>
                      <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-muted-foreground w-12 shrink-0">Label</label>
                    <input
                      type="text"
                      value={cfg.button_label ?? ''}
                      onChange={e => onUpdateWidget({ config: { ...cfg, button_label: e.target.value } })}
                      placeholder="Run"
                      className="h-6 flex-1 text-[11px] rounded border border-input bg-input text-foreground px-2 focus:outline-none"
                    />
                  </div>
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-muted-foreground w-12 shrink-0">Confirm</label>
                    <input
                      type="text"
                      value={cfg.confirm_text ?? ''}
                      onChange={e => onUpdateWidget({ config: { ...cfg, confirm_text: e.target.value || undefined } })}
                      placeholder="Blank = run on one click"
                      className="h-6 flex-1 text-[11px] rounded border border-input bg-input text-foreground px-2 focus:outline-none"
                    />
                  </div>
                  <p className="text-[10px] text-muted-foreground/70 leading-snug">
                    On a record page the run receives that record&apos;s id, so the
                    workflow can act on the row the page is showing.
                  </p>
                </>
              )}
              {/* Drill-down target. On a chart or kanban, clicking a
                  slice/column always cross-filters this page and the target
                  adds an "Open …" action carrying that selection as ?filters=.
                  On a `count` tile there is no selection, so the whole tile
                  becomes the link and the target opens unfiltered. */}
              {DRILL_SOURCE_TYPES.has(cell.widget.type) && (
                <>
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-muted-foreground w-12 shrink-0">Drill to</label>
                    <div className="relative">
                      <select
                        value={cfg.drill_kind ?? ''}
                        onChange={e => onUpdateWidget({ config: {
                          ...cfg,
                          drill_kind: (e.target.value || undefined) as 'page' | 'data_grid' | undefined,
                          drill_page_id: undefined,
                          drill_grid_id: undefined,
                          drill_label: undefined,
                        } })}
                        className="h-6 text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none"
                      >
                        <option value="">None (filter only)</option>
                        <option value="page">Page in app</option>
                        <option value="data_grid">Data grid</option>
                      </select>
                      <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                    </div>
                  </div>
                  {cfg.drill_kind === 'page' && (
                    <div className="flex items-center gap-2">
                      <label className="text-[11px] text-muted-foreground w-12 shrink-0">Page</label>
                      <div className="relative flex-1">
                        <select
                          value={cfg.drill_page_id ?? ''}
                          onChange={e => onUpdateWidget({ config: {
                            ...cfg,
                            drill_page_id: e.target.value || undefined,
                            // Name captured now: the published portal is
                            // anonymous and can't read the pages API later.
                            drill_label: dashboards.find(d => d.id === e.target.value)?.name,
                          } })}
                          className="h-6 w-full text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none"
                        >
                          <option value="">— select —</option>
                          {dashboards.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
                        </select>
                        <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                      </div>
                    </div>
                  )}
                  {cfg.drill_kind === 'data_grid' && (
                    <div className="flex items-center gap-2">
                      <label className="text-[11px] text-muted-foreground w-12 shrink-0">Grid</label>
                      <div className="relative flex-1">
                        <select
                          value={cfg.drill_grid_id ?? ''}
                          onChange={e => onUpdateWidget({ config: {
                            ...cfg,
                            drill_grid_id: e.target.value || undefined,
                            drill_label: dataGrids.find(g => g.id === e.target.value)?.name,
                          } })}
                          className="h-6 w-full text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none"
                        >
                          <option value="">— select —</option>
                          {dataGrids.map(g => <option key={g.id} value={g.id}>{g.name}</option>)}
                        </select>
                        <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                      </div>
                    </div>
                  )}
                </>
              )}
              {/* Record target, for widget types whose rows/cards are records.
                  A kanban card click opens this page for that card's record
                  (instead of the linked-form popup); a grid row gets an "open
                  record" button, and a list/activity row becomes clickable.
                  The page needs a form widget with record_source: 'url' to
                  hydrate from ?record=. */}
              {RECORD_TARGET_TYPES.has(cell.widget.type) && (
                <div className="flex items-center gap-2">
                  <label
                    className="text-[11px] text-muted-foreground w-12 shrink-0"
                    title={cell.widget.type === 'kanban'
                      ? 'Page a card click opens, for that card’s record'
                      : 'Page a row opens, for that row’s record'}
                  >
                    Opens
                  </label>
                  <div className="relative flex-1">
                    <select
                      value={cfg.record_page_id ?? ''}
                      onChange={e => onUpdateWidget({ config: {
                        ...cfg,
                        record_page_id: e.target.value || undefined,
                      } })}
                      className="h-6 w-full text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none"
                    >
                      <option value="">
                        {cell.widget.type === 'kanban' ? 'Linked form popup' : 'Nothing'}
                      </option>
                      {dashboards.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
                    </select>
                    <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                  </div>
                </div>
              )}
              {/* table/report: page size + pagination */}
              {(cell.widget.type === 'table' || cell.widget.type === 'report') && (
                <>
                  <div className="flex items-center gap-2">
                    <label className="text-[11px] text-muted-foreground w-16 shrink-0">Rows/page</label>
                    <div className="relative">
                      <select
                        value={cfg.page_size ?? 10}
                        onChange={e => onUpdateWidget({ config: { ...cfg, page_size: Number(e.target.value) } })}
                        className="h-6 text-[11px] rounded border border-input bg-input text-foreground pl-2 pr-5 appearance-none focus:outline-none"
                      >
                        {[5, 10, 25, 50, 100].map(n => <option key={n} value={n}>{n}</option>)}
                      </select>
                      <ChevronDown className="pointer-events-none absolute right-1 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                    </div>
                  </div>
                  <label className="flex items-center gap-2 text-[11px] text-muted-foreground cursor-pointer">
                    <div
                      onClick={() => onUpdateWidget({ config: { ...cfg, show_pagination: !(cfg.show_pagination ?? true) } })}
                      className={cn('relative h-3.5 w-6 rounded-full cursor-pointer transition-colors', (cfg.show_pagination ?? true) ? 'bg-primary' : 'bg-muted')}
                    >
                      <span className={cn('absolute top-0.5 h-2.5 w-2.5 rounded-full bg-white shadow transition-transform', (cfg.show_pagination ?? true) ? 'translate-x-2.5' : 'translate-x-0.5')} />
                    </div>
                    Show pagination
                  </label>
                </>
              )}
              {/* agent widget: builder-locked runtime (baked into the published page) */}
              {cell.widget.type === 'agent' && (
                <div className="flex items-start gap-2">
                  <label className="text-[11px] text-muted-foreground w-16 shrink-0 pt-1">Runtime</label>
                  <div className="flex-1">
                    <RuntimePicker
                      orgId={orgId}
                      value={cfg.runtime_id ?? null}
                      onChange={(v) => onUpdateWidget({ config: { ...cfg, runtime_id: v ?? undefined } })}
                      label=""
                      description="Auto = run in-process. Published users run the agent's tool calls on the runtime you pick here (locked at publish)."
                    />
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ── Page ────────────────────────────────────────────────────────────────────

export function DashboardBuilderPage() {
  const { orgId, appId, dashboardId } = useParams<{
    orgId: string; appId: string; dashboardId: string
  }>()
  const navigate = useNavigate()
  const qc = useQueryClient()


  // ── Remote data ────────────────────────────────────────────────────────────

  const { data: dashboard } = useQuery({
    queryKey: ['dashboard', dashboardId],
    queryFn: () => dashboardsApi.get(orgId!, appId!, dashboardId!),
    enabled: !!dashboardId,
  })

  // Custom (AI) pages are edited in the dedicated code/AI builder, not the
  // widget builder — redirect if someone lands here directly.
  useEffect(() => {
    if (dashboard?.page_kind === 'custom') {
      navigate(`/orgs/${orgId}/apps/${appId}/pages/${dashboardId}/custom`, { replace: true })
    }
  }, [dashboard?.page_kind, orgId, appId, dashboardId, navigate])

  const { data: forms = [] } = useQuery({
    queryKey: ['forms', orgId, appId],
    queryFn: () => formsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: reports = [] } = useQuery({
    queryKey: ['reports', orgId, appId],
    queryFn: () => reportsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: dataGrids = [] } = useQuery({
    queryKey: ['data-grids', appId],
    queryFn: () => dataGridsApi.list(appId!),
    enabled: !!appId,
  })

  // Role names for the `visible_to_roles` picker. Builder-only, so it doesn't
  // cost the viewer anything.
  const { data: roles = [] } = useQuery({
    queryKey: ['roles', appId],
    queryFn: () => rolesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })

  const { data: workflows = [] } = useQuery({
    queryKey: ['workflows', appId],
    queryFn: () => workflowsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: views = [] } = useQuery({
    queryKey: ['views', appId],
    queryFn: () => viewsApi.list(appId!),
    enabled: !!appId,
  })

  const { data: allPages = [] } = useQuery({
    queryKey: ['dashboards', orgId, appId],
    queryFn: () => dashboardsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: sections = [] } = useQuery({
    queryKey: ['sections', orgId, appId],
    queryFn: () => sectionsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  // ── Local layout state ─────────────────────────────────────────────────────

  const [tabs, setTabs] = useState<TabDef[]>([])
  const [activeTabId, setActiveTabId] = useState<string>('')
  const [initialized, setInitialized] = useState(false)
  const [pageIcon, setPageIcon] = useState<string | null>(null)
  const [pageIconColor, setPageIconColor] = useState<string | null>(null)
  const [pageHidden, setPageHidden] = useState(false)
  /** Page-level auto-refresh default, inherited by every widget that doesn't
   *  set its own. `null` = off. */
  const [pageRefresh, setPageRefresh] = useState<number | null>(null)
  const [pendingWidget, setPendingWidget] = useState<PendingWidget | null>(null)
  const [editingTabId, setEditingTabId] = useState<string | null>(null)
  const [draggingCell, setDraggingCell] = useState<{ rowId: string; cellId: string } | null>(null)
  const [dropTargetCellId, setDropTargetCellId] = useState<string | null>(null)

  useEffect(() => {
    if (!dashboard || initialized) return
    const saved = dashboard.layout as ({ tabs?: any[] } & PageLayoutMeta) | undefined
    const loadedTabs = saved?.tabs && saved.tabs.length > 0
      ? saved.tabs.map(migrateTab)
      : [{ id: crypto.randomUUID(), label: 'Main', rows: [] }]
    setTabs(loadedTabs)
    setActiveTabId(loadedTabs[0].id)
    setPageIcon(saved?.icon ?? null)
    setPageIconColor(saved?.iconColor ?? null)
    setPageHidden(saved?.hidden === true)
    setPageRefresh(typeof saved?.refresh_seconds === 'number' ? saved.refresh_seconds : null)
    setInitialized(true)
  }, [dashboard, initialized])

  // Escape key clears pending widget
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPendingWidget(null)
    }
    document.addEventListener('keydown', handler)
    return () => document.removeEventListener('keydown', handler)
  }, [])

  const activeTab = tabs.find((t) => t.id === activeTabId) ?? tabs[0]

  // ── Save ───────────────────────────────────────────────────────────────────

  const [saveStatus, setSaveStatus] = useState<'idle' | 'saved' | 'error'>('idle')

  // Every write goes through here: `layout` holds the page-level settings as
  // well as the tabs, so building it in one place is what stops the icon
  // pickers and the visibility toggle from clobbering each other's key.
  const buildLayout = useCallback(
    (over: { tabs?: TabDef[] } & PageLayoutMeta = {}) => {
      const next = {
        tabs, icon: pageIcon, iconColor: pageIconColor, hidden: pageHidden,
        refresh_seconds: pageRefresh ?? undefined, ...over,
      }
      return {
        tabs: next.tabs,
        ...(next.icon ? { icon: next.icon } : {}),
        ...(next.iconColor ? { iconColor: next.iconColor } : {}),
        ...(next.hidden ? { hidden: true } : {}),
        // Written back even though nothing in the builder canvas reads it —
        // this function is the ONLY writer of `layout`, so a key it drops is a
        // key the next save silently deletes from an AI-authored page.
        ...(next.refresh_seconds ? { refresh_seconds: next.refresh_seconds } : {}),
      }
    },
    [tabs, pageIcon, pageIconColor, pageHidden, pageRefresh],
  )

  const saveMutation = useMutation({
    mutationFn: (layout: Record<string, unknown>) =>
      dashboardsApi.update(orgId!, appId!, dashboardId!, { layout }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['dashboard', dashboardId] })
      qc.invalidateQueries({ queryKey: ['dashboards', orgId, appId] })
      setSaveStatus('saved')
      setTimeout(() => setSaveStatus('idle'), 2000)
    },
    onError: () => setSaveStatus('error'),
  })

  const save = useCallback(() => saveMutation.mutate(buildLayout()), [buildLayout, saveMutation])

  const handleIconChange = (icon: string) => {
    setPageIcon(icon)
    dashboardsApi.update(orgId!, appId!, dashboardId!, { layout: buildLayout({ icon }) })
  }

  const handleIconColorChange = (iconColor: string) => {
    setPageIconColor(iconColor)
    dashboardsApi.update(orgId!, appId!, dashboardId!, { layout: buildLayout({ iconColor }) })
  }

  const handleHiddenChange = (hidden: boolean) => {
    setPageHidden(hidden)
    // Persist immediately, like the icon pickers — a toggle that needs a
    // separate Save press reads as broken.
    saveMutation.mutate(buildLayout({ hidden }))
  }

  // ── Tab operations ─────────────────────────────────────────────────────────

  const addTab = () => {
    const newTab: TabDef = { id: crypto.randomUUID(), label: `Tab ${tabs.length + 1}`, rows: [] }
    const newTabs = [...tabs, newTab]
    setTabs(newTabs)
    setActiveTabId(newTab.id)
  }

  const removeTab = (tabId: string) => {
    if (tabs.length <= 1) return
    const newTabs = tabs.filter((t) => t.id !== tabId)
    setTabs(newTabs)
    if (activeTabId === tabId) setActiveTabId(newTabs[0].id)
    if (editingTabId === tabId) setEditingTabId(null)
  }

  // Local-only: renames persist when the user hits Save, like other edits.
  const renameTab = (tabId: string, label: string) => {
    setTabs(tabs.map((t) => t.id === tabId ? { ...t, label } : t))
  }

  // Drag-to-reorder tabs. A small activation distance keeps a plain click on a
  // tab (to switch to it) from being treated as a drag.
  const tabSensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 4 } }))
  const reorderTabs = (event: DragEndEvent) => {
    const { active, over } = event
    if (!over || active.id === over.id) return
    const oldIndex = tabs.findIndex((t) => t.id === active.id)
    const newIndex = tabs.findIndex((t) => t.id === over.id)
    if (oldIndex < 0 || newIndex < 0) return
    setTabs(arrayMove(tabs, oldIndex, newIndex))
  }

  // ── Row operations ─────────────────────────────────────────────────────────

  const addRow = (columns: 1 | 2 | 3 | 4) => {
    const row: RowDef = {
      id: crypto.randomUUID(),
      columns,
      cells: Array.from({ length: columns }, () => ({ id: crypto.randomUUID() })),
    }
    setTabs(prev => prev.map(t => t.id === activeTabId ? { ...t, rows: [...(t.rows ?? []), row] } : t))
  }

  const removeRow = (rowId: string) => {
    setTabs(prev => prev.map(t => t.id === activeTabId ? { ...t, rows: t.rows.filter(r => r.id !== rowId) } : t))
  }

  /** Apply a width preset to a row. `null` clears every span, which puts the
   *  row back on the equal-slots grid every page used before widths existed —
   *  so "Equal" is a true undo, not an explicit 6/6. */
  const setRowPreset = (rowId: string, spans: number[] | null) => {
    setTabs(prev => prev.map(t => {
      if (t.id !== activeTabId) return t
      return {
        ...t,
        rows: t.rows.map(r => r.id !== rowId ? r : {
          ...r,
          cells: r.cells.map((c, i) => {
            const next: CellDef = { id: c.id, widget: c.widget }
            if (spans?.[i]) next.span = spans[i]
            return next
          }),
        }),
      }
    }))
  }

  const moveRow = (rowId: string, dir: -1 | 1) => {
    setTabs(prev => prev.map(t => {
      if (t.id !== activeTabId) return t
      const idx = t.rows.findIndex(r => r.id === rowId)
      if (idx === -1) return t
      const newIdx = idx + dir
      if (newIdx < 0 || newIdx >= t.rows.length) return t
      const rows = [...t.rows];
      [rows[idx], rows[newIdx]] = [rows[newIdx], rows[idx]]
      return { ...t, rows }
    }))
  }

  const placeWidget = (rowId: string, cellId: string) => {
    if (!pendingWidget) return
    const widget: WidgetDef = {
      id: crypto.randomUUID(),
      type: pendingWidget.type,
      title: pendingWidget.title,
      source_id: pendingWidget.source_id,
      col_span: 1,
      config: pendingWidget.config,
    }
    setTabs(prev => prev.map(t =>
      t.id === activeTabId
        ? { ...t, rows: t.rows.map(r => r.id === rowId ? { ...r, cells: r.cells.map(c => c.id === cellId ? { ...c, widget } : c) } : r) }
        : t
    ))
    setPendingWidget(null)
  }

  const clearCell = (rowId: string, cellId: string) => {
    setTabs(prev => prev.map(t =>
      t.id === activeTabId
        ? { ...t, rows: t.rows.map(r => r.id === rowId ? { ...r, cells: r.cells.map(c => c.id === cellId ? { ...c, widget: undefined } : c) } : r) }
        : t
    ))
  }

  const moveCellWidget = (fromRowId: string, fromCellId: string, toRowId: string, toCellId: string) => {
    if (fromRowId === toRowId && fromCellId === toCellId) return
    setTabs(prev => prev.map(t => {
      if (t.id !== activeTabId) return t
      const fromRow = t.rows.find(r => r.id === fromRowId)
      const fromCell = fromRow?.cells.find(c => c.id === fromCellId)
      const toRow = t.rows.find(r => r.id === toRowId)
      const toCell = toRow?.cells.find(c => c.id === toCellId)
      if (!fromCell?.widget) return t
      const fromWidget = fromCell.widget
      const toWidget = toCell?.widget
      return {
        ...t,
        rows: t.rows.map(r => ({
          ...r,
          cells: r.cells.map(c => {
            if (r.id === fromRowId && c.id === fromCellId) return { ...c, widget: toWidget }
            if (r.id === toRowId && c.id === toCellId) return { ...c, widget: fromWidget }
            return c
          }),
        })),
      }
    }))
  }

  const updateCellWidget = (rowId: string, cellId: string, updates: Partial<WidgetDef>) => {
    setTabs(prev => prev.map(t =>
      t.id === activeTabId
        ? { ...t, rows: t.rows.map(r => r.id === rowId ? { ...r, cells: r.cells.map(c => c.id === cellId && c.widget ? { ...c, widget: { ...c.widget, ...updates } } : c) } : r) }
        : t
    ))
  }

  // ── Render ─────────────────────────────────────────────────────────────────

  const allWidgets = activeTab?.rows.flatMap(r => r.cells.map(c => c.widget).filter(Boolean)) ?? []
  const addedFormIds = new Set(allWidgets.filter(w => w!.type === 'form').map(w => w!.source_id))
  const addedReportIds = new Set(allWidgets.filter(w => w!.type === 'report').map(w => w!.source_id))
  const addedTableIds = new Set(allWidgets.filter(w => w!.type === 'table').map(w => w!.source_id))
  const addedKanbanIds = new Set(allWidgets.filter(w => w!.type === 'kanban').map(w => w!.source_id))
  const addedScheduleIds = new Set(allWidgets.filter(w => w!.type === 'schedule').map(w => w!.source_id))
  const addedChartIds = new Set(allWidgets.filter(w => w!.type === 'chart').map(w => w!.source_id))
  const addedMapIds = new Set(allWidgets.filter(w => w!.type === 'map').map(w => w!.source_id))
  const addedTimesheetIds = new Set(allWidgets.filter(w => w!.type === 'timesheet').map(w => w!.source_id))

  const kanbans = reports.filter((r) => r.report_type === 'kanban')
  const schedules = reports.filter((r) => r.report_type === 'schedule')
  const charts = reports.filter((r) => r.report_type === 'chart')
  const maps = reports.filter((r) => r.report_type === 'map')
  const timesheets = reports.filter((r) => r.report_type === 'timesheet')
  const nonKanbanReports = reports.filter((r) => !['kanban', 'schedule', 'chart', 'map', 'timesheet'].includes(r.report_type))

  // Suppress unused variable warnings for addedXxxIds sets (kept for potential future use)
  void addedFormIds; void addedReportIds; void addedTableIds; void addedKanbanIds
  void addedScheduleIds; void addedChartIds; void addedMapIds; void addedTimesheetIds

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center gap-3 mb-4 shrink-0">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/pages`)}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <IconPicker value={pageIcon} onChange={handleIconChange} color={pageIconColor} onColorChange={handleIconColorChange} />
        <div className="flex-1">
          <h1 className="text-xl font-semibold text-foreground">{dashboard?.name ?? 'Dashboard Builder'}</h1>
          {dashboard?.description && (
            <p className="text-sm text-muted-foreground">{dashboard.description}</p>
          )}
        </div>
        <PageVisibilityToggle hidden={pageHidden} onChange={handleHiddenChange} disabled={!initialized} />
        {/* Page-level auto-refresh. Every widget inherits it unless it carries
            its own `refresh_seconds`. */}
        <div className="flex items-center gap-1.5" title={`Re-read this page's data on a timer. Minimum ${MIN_REFRESH_SECONDS} seconds; polling pauses while the tab is hidden.`}>
          <RefreshCw className="h-3.5 w-3.5 text-muted-foreground" />
          <input
            type="number"
            min={MIN_REFRESH_SECONDS}
            step={5}
            disabled={!initialized}
            value={pageRefresh ?? ''}
            onChange={e => {
              const n = Number(e.target.value)
              const next = Number.isFinite(n) && n > 0 ? n : null
              setPageRefresh(next)
              setSaveStatus('idle')
              saveMutation.mutate(buildLayout({ refresh_seconds: next ?? undefined }))
            }}
            placeholder="Refresh"
            className="h-7 w-24 text-xs rounded border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
          />
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() =>
            navigate(`/orgs/${orgId}/apps/${appId}/pages/${dashboardId}/view`, {
              state: { previewLayout: { tabs, icon: pageIcon, iconColor: pageIconColor } },
            })
          }
        >
          <Eye className="h-3.5 w-3.5" />
          Preview
        </Button>
        <Button
          size="sm"
          onClick={save}
          isLoading={saveMutation.isPending}
          variant={saveStatus === 'error' ? 'destructive' : saveStatus === 'saved' ? 'outline' : 'default'}
        >
          <Save className="h-3.5 w-3.5" />
          {saveStatus === 'saved' ? 'Saved!' : saveStatus === 'error' ? 'Failed' : 'Save'}
        </Button>
        {/* Per-page publish / unpublished-changes pill removed — publishing
            is now an app-wide action (use the top-level Publish app flow).
            Page-level draft state still saves via the Save button above. */}
      </div>

      <div className="grid grid-cols-[240px_1fr] gap-5 flex-1 min-h-0">
        {/* ── Left: widget library ─────────────────────────────────────────── */}
        <div className="flex flex-col gap-4 overflow-y-auto">
          {/* Pending widget banner */}
          {pendingWidget && (
            <div className="mb-3 px-2 py-1.5 rounded-md bg-primary/10 border border-primary/30 text-xs text-primary flex items-center justify-between">
              <span>Click a cell to place <strong>{pendingWidget.title}</strong></span>
              <button onClick={() => setPendingWidget(null)}><X className="h-3 w-3" /></button>
            </div>
          )}

          {/* Forms */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
              Forms
            </p>
            {forms.length === 0 ? (
              <p className="text-xs text-muted-foreground px-1">No forms in this app</p>
            ) : (
              <div className="space-y-1.5">
                {forms.map((f) => (
                  <button
                    key={f.id}
                    onClick={() => setPendingWidget({ type: 'form', source_id: f.id, title: f.name, config: undefined })}
                    className={cn(
                      'w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
                      pendingWidget?.source_id === f.id && pendingWidget?.type === 'form'
                        ? 'border-primary bg-primary/10'
                        : 'border-border hover:border-info/50 hover:bg-info/5',
                    )}
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <FileText className="h-3.5 w-3.5 text-info shrink-0" />
                      <span className="truncate text-foreground">{f.name}</span>
                    </span>
                    <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-info shrink-0" />
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Reports */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
              Reports
            </p>
            {nonKanbanReports.length === 0 ? (
              <p className="text-xs text-muted-foreground px-1">No reports in this app</p>
            ) : (
              <div className="space-y-1.5">
                {nonKanbanReports.map((r) => (
                  <button
                    key={r.id}
                    onClick={() => setPendingWidget({ type: 'report', source_id: r.id, title: r.name })}
                    className={cn(
                      'w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
                      pendingWidget?.source_id === r.id && pendingWidget?.type === 'report'
                        ? 'border-primary bg-primary/10'
                        : 'border-border hover:border-accent/50 hover:bg-accent/5',
                    )}
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <BarChart2 className="h-3.5 w-3.5 text-accent shrink-0" />
                      <span className="truncate text-foreground">{r.name}</span>
                    </span>
                    <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-accent shrink-0" />
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Tables picker removed — Pages now compose from DataGrids, which
              wrap a table with column overrides, save modes, and rules.
              Existing pages with `widget.type === 'table'` still render via
              the legacy InlineTableWidget for backwards compatibility. */}

          {/* Data Grids */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
              Data Grids
            </p>
            {dataGrids.length === 0 ? (
              <p className="text-xs text-muted-foreground px-1">
                No data grids yet — <button onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/data-grids`)} className="text-primary hover:underline">create one</button>
              </p>
            ) : (
              <div className="space-y-1.5">
                {dataGrids.map((g) => (
                  <button
                    key={g.id}
                    onClick={() => setPendingWidget({ type: 'data_grid', source_id: g.id, title: g.name })}
                    className={cn(
                      'w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
                      pendingWidget?.source_id === g.id && pendingWidget?.type === 'data_grid'
                        ? 'border-primary bg-primary/10'
                        : 'border-border hover:border-info/50 hover:bg-info/5',
                    )}
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <Grid3x3 className="h-3.5 w-3.5 text-info shrink-0" />
                      <span className="truncate text-foreground">{g.name}</span>
                    </span>
                    <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-info shrink-0" />
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Kanbans */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
              Kanbans
            </p>
            {kanbans.length === 0 ? (
              <p className="text-xs text-muted-foreground px-1">No kanban boards yet — create one from Kanbans in the sidebar</p>
            ) : (
              <div className="space-y-1.5">
                {kanbans.map((k) => (
                  <button
                    key={k.id}
                    onClick={() => setPendingWidget({ type: 'kanban', source_id: k.id, title: k.name })}
                    className={cn(
                      'w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
                      pendingWidget?.source_id === k.id && pendingWidget?.type === 'kanban'
                        ? 'border-primary bg-primary/10'
                        : 'border-border hover:border-warning/50 hover:bg-warning/5',
                    )}
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <KanbanSquare className="h-3.5 w-3.5 text-warning shrink-0" />
                      <span className="truncate text-foreground">{k.name}</span>
                    </span>
                    <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-warning shrink-0" />
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Charts */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
              Charts
            </p>
            {charts.length === 0 ? (
              <p className="text-xs text-muted-foreground px-1">No charts yet — create one from Charts in the sidebar</p>
            ) : (
              <div className="space-y-1.5">
                {charts.map((c) => (
                  <button
                    key={c.id}
                    onClick={() => setPendingWidget({ type: 'chart', source_id: c.id, title: c.name })}
                    className={cn(
                      'w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
                      pendingWidget?.source_id === c.id && pendingWidget?.type === 'chart'
                        ? 'border-primary bg-primary/10'
                        : 'border-border hover:border-accent/50 hover:bg-accent/5',
                    )}
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <BarChart2 className="h-3.5 w-3.5 text-accent shrink-0" />
                      <span className="truncate text-foreground">{c.name}</span>
                    </span>
                    <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-accent shrink-0" />
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Schedules */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
              Schedules
            </p>
            {schedules.length === 0 ? (
              <p className="text-xs text-muted-foreground px-1">No schedules yet — create one from Schedules in the sidebar</p>
            ) : (
              <div className="space-y-1.5">
                {schedules.map((s) => (
                  <button
                    key={s.id}
                    onClick={() => setPendingWidget({ type: 'schedule', source_id: s.id, title: s.name })}
                    className={cn(
                      'w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
                      pendingWidget?.source_id === s.id && pendingWidget?.type === 'schedule'
                        ? 'border-primary bg-primary/10'
                        : 'border-border hover:border-info/50 hover:bg-info/5',
                    )}
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <CalendarDays className="h-3.5 w-3.5 text-info shrink-0" />
                      <span className="truncate text-foreground">{s.name}</span>
                    </span>
                    <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-info shrink-0" />
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Maps */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
              Maps
            </p>
            {maps.length === 0 ? (
              <p className="text-xs text-muted-foreground px-1">No maps yet — create one from Maps in the sidebar</p>
            ) : (
              <div className="space-y-1.5">
                {maps.map((m) => (
                  <button
                    key={m.id}
                    onClick={() => setPendingWidget({ type: 'map', source_id: m.id, title: m.name })}
                    className={cn(
                      'w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
                      pendingWidget?.source_id === m.id && pendingWidget?.type === 'map'
                        ? 'border-primary bg-primary/10'
                        : 'border-border hover:border-info/50 hover:bg-info/5',
                    )}
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <Map className="h-3.5 w-3.5 text-info shrink-0" />
                      <span className="truncate text-foreground">{m.name}</span>
                    </span>
                    <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-info shrink-0" />
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Timesheets */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
              Timesheets
            </p>
            {timesheets.length === 0 ? (
              <p className="text-xs text-muted-foreground px-1">No timesheets yet — create one from Timesheets in the sidebar</p>
            ) : (
              <div className="space-y-1.5">
                {timesheets.map((ts) => (
                  <button
                    key={ts.id}
                    onClick={() => setPendingWidget({ type: 'timesheet', source_id: ts.id, title: ts.name })}
                    className={cn(
                      'w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
                      pendingWidget?.source_id === ts.id && pendingWidget?.type === 'timesheet'
                        ? 'border-primary bg-primary/10'
                        : 'border-border hover:border-info/50 hover:bg-info/5',
                    )}
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <Clock className="h-3.5 w-3.5 text-info shrink-0" />
                      <span className="truncate text-foreground">{ts.name}</span>
                    </span>
                    <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-info shrink-0" />
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Navigation */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
              Navigation
            </p>
            <button
              onClick={() => setPendingWidget({ type: 'link', source_id: '', title: 'Link / Button', config: { link_type: 'page', button_label: 'Go', button_variant: 'default' } })}
              className={cn(
                'w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
                pendingWidget?.type === 'link'
                  ? 'border-primary bg-primary/10'
                  : 'border-border hover:border-primary/50 hover:bg-primary/5',
              )}
            >
              <span className="flex items-center gap-2 min-w-0">
                <Link2 className="h-3.5 w-3.5 text-primary shrink-0" />
                <span className="truncate text-foreground">Link / Button</span>
              </span>
              <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-primary shrink-0" />
            </button>
            {/* The one widget that writes. Placed with no workflow yet — pick
                one in the cell's config panel. */}
            <button
              onClick={() => setPendingWidget({ type: 'action', source_id: '', title: '', config: { button_label: 'Run', button_variant: 'default' } })}
              className={cn(
                'mt-1.5 w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
                pendingWidget?.type === 'action'
                  ? 'border-primary bg-primary/10'
                  : 'border-border hover:border-primary/50 hover:bg-primary/5',
              )}
            >
              <span className="flex items-center gap-2 min-w-0">
                <Play className="h-3.5 w-3.5 text-primary shrink-0" />
                <span className="truncate text-foreground">Run workflow</span>
              </span>
              <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-primary shrink-0" />
            </button>
          </div>

          {/* Layout — sourceless primitives, so a page can carry a headline and
              be grouped instead of being a flat stack of data widgets. */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
              Layout
            </p>
            <div className="space-y-1.5">
              {LAYOUT_PRIMITIVES.map(({ type, label, icon: Icon, config }) => (
                <button
                  key={type}
                  onClick={() => setPendingWidget({ type, source_id: '', title: label, config })}
                  className={cn(
                    'w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
                    pendingWidget?.type === type
                      ? 'border-primary bg-primary/10'
                      : 'border-border hover:border-primary/50 hover:bg-primary/5',
                  )}
                >
                  <span className="flex items-center gap-2 min-w-0">
                    <Icon className="h-3.5 w-3.5 text-primary shrink-0" />
                    <span className="truncate text-foreground">{label}</span>
                  </span>
                  <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-primary shrink-0" />
                </button>
              ))}
            </div>
          </div>

          {/* Metrics & lists — sourceless, but data-backed: each one carries
              its own sources in `config`, so one widget owns a whole KPI strip
              or a whole short list. */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
              Metrics &amp; Lists
            </p>
            <div className="space-y-1.5">
              {COMPOSED_WIDGETS.map(({ type, label, icon: Icon, config }) => (
                <button
                  key={type}
                  onClick={() => setPendingWidget({ type, source_id: '', title: label, config })}
                  className={cn(
                    'w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
                    pendingWidget?.type === type
                      ? 'border-primary bg-primary/10'
                      : 'border-border hover:border-primary/50 hover:bg-primary/5',
                  )}
                >
                  <span className="flex items-center gap-2 min-w-0">
                    <Icon className="h-3.5 w-3.5 text-primary shrink-0" />
                    <span className="truncate text-foreground">{label}</span>
                  </span>
                  <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-primary shrink-0" />
                </button>
              ))}
            </div>
          </div>

          {/* Agents */}
          <AgentPickerSection
            orgId={orgId!}
            appId={appId!}
            pendingWidget={pendingWidget}
            onPick={(agent) => setPendingWidget({ type: 'agent', source_id: agent.id, title: agent.name })}
          />

          {/* Sections — reusable AI-built blocks */}
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
              Sections
            </p>
            {sections.length === 0 ? (
              <p className="text-xs text-muted-foreground px-1">No sections in this app</p>
            ) : (
              <div className="space-y-1.5">
                {sections.map((s) => (
                  <button
                    key={s.id}
                    onClick={() => setPendingWidget({ type: 'section', source_id: '', title: s.name, config: { section_id: s.id } })}
                    className={cn(
                      'w-full flex items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-left text-sm transition-colors group',
                      pendingWidget?.type === 'section' && pendingWidget?.config?.section_id === s.id
                        ? 'border-primary bg-primary/10'
                        : 'border-border hover:border-primary/50 hover:bg-primary/5',
                    )}
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <Layers className="h-3.5 w-3.5 text-primary shrink-0" />
                      <span className="truncate text-foreground">{s.name}</span>
                    </span>
                    <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-primary shrink-0" />
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="mt-auto pt-2 border-t border-border">
            <p className="text-[11px] text-muted-foreground leading-relaxed">
              Select a widget, then click an empty cell to place it.
            </p>
          </div>
        </div>

        {/* ── Right: canvas ────────────────────────────────────────────────── */}
        <div className="flex flex-col min-h-0">
          {/* Tab bar */}
          <div className="flex items-center gap-1 border-b border-border pb-0 mb-4 flex-wrap">
            <DndContext sensors={tabSensors} collisionDetection={closestCenter} onDragEnd={reorderTabs}>
            <SortableContext items={tabs.map((t) => t.id)} strategy={horizontalListSortingStrategy}>
            {tabs.map((tab) => (
              <SortableTab
                key={tab.id}
                id={tab.id}
                className={`flex items-center gap-1 px-3 py-1.5 rounded-t-md border-b-2 text-sm cursor-pointer transition-colors ${
                  tab.id === activeTabId
                    ? 'border-primary text-primary font-medium bg-primary/5'
                    : 'border-transparent text-muted-foreground hover:text-foreground'
                }`}
                onClick={() => setActiveTabId(tab.id)}
              >
                {(handle) => (
                <>
                <button
                  type="button"
                  {...handle.attributes}
                  {...handle.listeners}
                  onClick={(e) => e.stopPropagation()}
                  className="cursor-grab active:cursor-grabbing touch-none text-muted-foreground/40 hover:text-muted-foreground"
                  title="Drag to reorder tab"
                  aria-label={`Drag to reorder ${tab.label}`}
                >
                  <GripVertical className="h-3 w-3" />
                </button>
                <TabLabelEditor
                  label={tab.label}
                  editing={editingTabId === tab.id}
                  onStartEdit={() => setEditingTabId(tab.id)}
                  onStopEdit={() => setEditingTabId(null)}
                  onSave={(label) => renameTab(tab.id, label)}
                />
                {tabs.length > 1 && (
                  <button
                    onClick={(e) => { e.stopPropagation(); removeTab(tab.id) }}
                    className="ml-1 text-muted-foreground/40 hover:text-destructive transition-colors"
                  >
                    <X className="h-3 w-3" />
                  </button>
                )}
                </>
                )}
              </SortableTab>
            ))}
            </SortableContext>
            </DndContext>
            <button
              onClick={addTab}
              className="flex items-center gap-1 px-2 py-1.5 text-xs text-muted-foreground hover:text-foreground transition-colors"
            >
              <Plus className="h-3.5 w-3.5" />
              Add Tab
            </button>
          </div>

          {/* Widget canvas */}
          <div className="overflow-y-auto flex-1 space-y-4">
            {(!activeTab?.rows || activeTab.rows.length === 0) ? (
              <div className="flex flex-col items-center justify-center flex-1 h-48 rounded-lg border border-dashed border-border text-center">
                <p className="text-sm text-muted-foreground">Add a row below to start building</p>
              </div>
            ) : (
              activeTab.rows.map((row, rowIdx) => (
                <div key={row.id}>
                  {/* Row controls */}
                  <div className="flex items-center gap-2 mb-1.5">
                    <span className="text-[10px] text-muted-foreground font-medium">{row.columns === 1 ? '1 column' : `${row.columns} columns`}</span>
                    {ROW_PRESETS[row.cells.length] && (
                      <div className="flex items-center gap-0.5">
                        {ROW_PRESETS[row.cells.length].map(preset => {
                          const active = preset.spans
                            ? row.cells.every((c, i) => c.span === preset.spans![i])
                            : row.cells.every(c => c.span === undefined)
                          return (
                            <button
                              key={preset.label}
                              onClick={() => setRowPreset(row.id, preset.spans)}
                              title={preset.spans ? 'Widths apply from tablet up; on a phone every cell stacks full-width' : 'Equal columns'}
                              className={cn(
                                'px-1.5 py-0.5 rounded text-[10px] transition-colors',
                                active
                                  ? 'bg-primary/10 text-primary'
                                  : 'text-muted-foreground/50 hover:text-foreground hover:bg-muted',
                              )}
                            >
                              {preset.label}
                            </button>
                          )
                        })}
                      </div>
                    )}
                    <button
                      onClick={() => moveRow(row.id, -1)}
                      disabled={rowIdx === 0}
                      className="p-0.5 rounded text-muted-foreground/40 hover:text-foreground disabled:opacity-20 disabled:pointer-events-none"
                    >
                      <ArrowUp className="h-3 w-3" />
                    </button>
                    <button
                      onClick={() => moveRow(row.id, 1)}
                      disabled={rowIdx === activeTab.rows.length - 1}
                      className="p-0.5 rounded text-muted-foreground/40 hover:text-foreground disabled:opacity-20 disabled:pointer-events-none"
                    >
                      <ArrowDown className="h-3 w-3" />
                    </button>
                    <button
                      onClick={() => removeRow(row.id)}
                      className="p-0.5 rounded text-muted-foreground/30 hover:text-destructive ml-auto"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                  {/* Row grid */}
                  <div className={cn(builderRowLayout(row).gridClass, 'gap-3')}>
                    {row.cells.map(cell => (
                      <BuilderCell
                        key={cell.id}
                        rowId={row.id}
                        cell={cell}
                        spanClass={builderRowLayout(row).spanClass(cell)}
                        pendingWidget={pendingWidget}
                        onPlace={() => placeWidget(row.id, cell.id)}
                        onClear={() => clearCell(row.id, cell.id)}
                        onUpdateWidget={(updates) => updateCellWidget(row.id, cell.id, updates)}
                        draggingCellId={draggingCell?.cellId ?? null}
                        onDragStart={() => setDraggingCell({ rowId: row.id, cellId: cell.id })}
                        onDrop={() => { if (draggingCell) moveCellWidget(draggingCell.rowId, draggingCell.cellId, row.id, cell.id) }}
                        onDragEnd={() => { setDraggingCell(null); setDropTargetCellId(null) }}
                        onDragEnter={() => setDropTargetCellId(cell.id)}
                        onDragLeave={() => setDropTargetCellId(prev => prev === cell.id ? null : prev)}
                        isDropTarget={dropTargetCellId === cell.id && draggingCell?.cellId !== cell.id}
                        tables={tables}
                        views={views}
                        dashboards={allPages.filter(p => p.id !== dashboardId)}
                        dataGrids={dataGrids}
                        workflows={workflows}
                        roles={roles}
                        orgId={orgId}
                      />
                    ))}
                  </div>
                </div>
              ))
            )}

            {/* Add row section */}
            <div className="pt-3 border-t border-dashed border-border">
              <p className="text-[10px] text-muted-foreground uppercase tracking-widest mb-2">Add row</p>
              <div className="flex gap-2">
                {([1, 2, 3, 4] as const).map(n => (
                  <button
                    key={n}
                    onClick={() => addRow(n)}
                    className="flex-1 py-2 rounded-md border border-dashed border-border text-xs text-muted-foreground hover:border-primary/50 hover:text-primary hover:bg-primary/5 transition-colors"
                  >
                    {n === 1 ? '1 col' : n === 2 ? '2 cols' : n === 3 ? '3 cols' : '4 cols'}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
