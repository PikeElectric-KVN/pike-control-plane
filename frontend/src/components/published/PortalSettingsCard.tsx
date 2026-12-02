/**
 * PortalSettingsCard — the author's control over published-portal chrome.
 *
 * Writes `app.config.portal`, which the portal reads live: a change here shows
 * up on the next portal load with no republish. `portalConfig.ts` owns the
 * shape and the defaults; this card only presents them.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Columns3, PanelLeft, PanelTop, SquareDashed } from 'lucide-react'
import { appsApi } from '@/api/apps'
import { dashboardsApi } from '@/api/reports'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { isPageHidden } from '@/pages/dashboards/pageLayout'
import { DARK_THEMES, LIGHT_THEMES, SYSTEM_THEME } from '@/lib/themes'
import {
  PORTAL_CHROME_KEYS,
  SHELL_SIZE_DEFAULT,
  SHELL_SIZE_MAX,
  SHELL_SIZE_MIN,
  readPortalConfig,
  writePortalConfig,
  type PortalChromeKey,
  type PortalConfig,
  type PortalNavMode,
} from '@/pages/published/portalConfig'
import { cn } from '@/utils/cn'

const NAV_OPTIONS: Array<{ value: PortalNavMode; label: string; icon: typeof PanelLeft; hint: string }> = [
  { value: 'sidebar', label: 'Sidebar', icon: PanelLeft, hint: 'A collapsible page list down the left. The default.' },
  { value: 'tabs', label: 'Top tabs', icon: Columns3, hint: 'Pages as tabs in the header. Best for a handful of pages.' },
  { value: 'none', label: 'None', icon: SquareDashed, hint: 'No page navigation. For single-page portals, or when pages link to each other.' },
]

const CHROME_LABELS: Record<PortalChromeKey, { label: string; hint: string }> = {
  show_search: { label: 'Search', hint: 'The search box and its ⌘K shortcut.' },
  show_notifications: { label: 'Notifications', hint: 'The bell and its unread badge.' },
  show_ai_chat: { label: 'AI chat', hint: 'The floating assistant bubble.' },
  show_theme_toggle: { label: 'Theme picker', hint: 'Lets each user choose a colour theme.' },
  show_all_apps: { label: 'All apps', hint: 'The link back to the portal app list.' },
  show_version_badge: { label: 'Version badge', hint: 'The published version number beside the app name.' },
  show_breadcrumb: { label: 'Breadcrumb', hint: 'A trail above the page showing how the user got here, with each step clickable. Hidden while they’re on the home page.' },
}

export function PortalSettingsCard({ orgId, appId }: { orgId: string; appId: string }) {
  const qc = useQueryClient()

  const { data: app } = useQuery({
    queryKey: ['app', orgId, appId],
    queryFn: () => appsApi.get(orgId, appId),
    enabled: !!orgId && !!appId,
  })

  const { data: dashboards = [] } = useQuery({
    queryKey: ['dashboards', orgId, appId],
    queryFn: () => dashboardsApi.list(orgId, appId),
    enabled: !!orgId && !!appId,
  })

  const portal = readPortalConfig(app?.config)

  const save = useMutation({
    mutationFn: (patch: PortalConfig) =>
      appsApi.update(orgId, appId, { config: writePortalConfig(app?.config, patch) }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['app', orgId, appId] }),
  })

  /** Built through a typed record so a computed key stays checked. */
  const saveChrome = (key: PortalChromeKey, value: boolean) => {
    const patch: Partial<Record<PortalChromeKey, boolean>> = { [key]: value }
    save.mutate(patch)
  }

  const customPages = dashboards.filter((d) => d.page_kind === 'custom')
  // A shell page frames the others, so it is not itself a destination.
  const homeCandidates = dashboards.filter((d) => d.id !== portal.shell_page_id)
  const shellActive = customPages.some((d) => d.id === portal.shell_page_id)

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm flex items-center gap-2">
          <PanelTop className="h-4 w-4 text-muted-foreground" />
          Published Portal
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-6">
        <p className="text-xs text-muted-foreground">
          How this app looks to end users at its published URL. Changes take effect immediately —
          no republish needed.
        </p>

        {/* ── Navigation ─────────────────────────────────────────────────── */}
        <div className="space-y-2">
          <p className="text-xs font-medium text-foreground">Navigation</p>
          <div className="grid grid-cols-3 gap-2">
            {NAV_OPTIONS.map(({ value, label, icon: Icon }) => (
              <button
                key={value}
                type="button"
                disabled={shellActive || save.isPending}
                onClick={() => save.mutate({ nav_mode: value })}
                className={cn(
                  'flex flex-col items-center gap-1 rounded-md border px-2 py-2.5 text-xs transition-colors',
                  portal.nav_mode === value
                    ? 'border-primary bg-primary/10 text-primary font-medium'
                    : 'border-border text-muted-foreground hover:bg-secondary hover:text-foreground',
                  (shellActive || save.isPending) && 'opacity-50 cursor-not-allowed',
                )}
              >
                <Icon className="h-4 w-4" />
                {label}
              </button>
            ))}
          </div>
          <p className="text-xs text-muted-foreground">
            {shellActive
              ? 'A shell page is providing the navigation, so the built-in navigation is off.'
              : NAV_OPTIONS.find((o) => o.value === portal.nav_mode)?.hint}
          </p>
        </div>

        {/* ── Theme ──────────────────────────────────────────────────────── */}
        <div className="space-y-2">
          <p className="text-xs font-medium text-foreground">Theme</p>
          <div className="flex flex-wrap gap-1.5">
            <button
              type="button"
              disabled={save.isPending}
              onClick={() => save.mutate({ theme: null })}
              className={cn(
                'rounded-md border px-2.5 py-1.5 text-xs transition-colors',
                portal.theme === null
                  ? 'border-primary bg-primary/10 text-primary font-medium'
                  : 'border-border text-muted-foreground hover:bg-secondary hover:text-foreground',
              )}
            >
              No default
            </button>
            {[...LIGHT_THEMES, ...DARK_THEMES, SYSTEM_THEME].map(({ value, label, color }) => (
              <button
                key={value}
                type="button"
                title={label}
                disabled={save.isPending}
                onClick={() => save.mutate({ theme: value })}
                className={cn(
                  'flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs transition-colors',
                  portal.theme === value
                    ? 'border-primary bg-primary/10 text-primary font-medium'
                    : 'border-border text-muted-foreground hover:bg-secondary hover:text-foreground',
                )}
              >
                <span
                  className="h-3 w-3 rounded-full border border-border/60 shrink-0"
                  style={{ backgroundColor: color }}
                />
                {label}
              </button>
            ))}
          </div>
          <p className="text-xs text-muted-foreground">
            The palette the portal opens in, so the app has a look of its own instead of inheriting
            whatever each viewer last picked elsewhere. It's a default, not a lock: with the theme
            picker on, a user's own choice still wins for the rest of their session. "No default"
            leaves their choice alone entirely.
          </p>
        </div>

        {/* ── Home page ──────────────────────────────────────────────────── */}
        <div className="space-y-2">
          <p className="text-xs font-medium text-foreground">Home page</p>
          <select
            value={portal.home_page_id ?? ''}
            disabled={save.isPending}
            onChange={(e) => save.mutate({ home_page_id: e.target.value || null })}
            className="w-full bg-background border border-border rounded-md px-2 py-1.5 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring"
          >
            <option value="">First page (default)</option>
            {homeCandidates.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}{isPageHidden(d.layout) ? ' — hidden from navigation' : ''}
              </option>
            ))}
          </select>
          <p className="text-xs text-muted-foreground">
            The page the portal opens on. A hidden page is allowed — it just won't be listed in
            navigation. If the chosen page is deleted or unpublished, the portal falls back to the
            first visible page.
          </p>
        </div>

        {/* ── Shell page ─────────────────────────────────────────────────── */}
        <div className="space-y-2">
          <p className="text-xs font-medium text-foreground">Shell page</p>
          <select
            value={portal.shell_page_id ?? ''}
            disabled={save.isPending}
            onChange={(e) => save.mutate({ shell_page_id: e.target.value || null })}
            className="w-full bg-background border border-border rounded-md px-2 py-1.5 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring"
          >
            <option value="">None (default)</option>
            {customPages.map((d) => (
              <option key={d.id} value={d.id}>{d.name}</option>
            ))}
          </select>
          <p className="text-xs text-muted-foreground">
            {customPages.length === 0
              ? 'A shell is a custom (AI-built) page rendered as a band around every other page — your own header or nav bar. This app has no custom pages yet.'
              : 'A custom page rendered as a band around every other page. It drives navigation with Pike.listPages() and Pike.navigate(), and hears which page is active through Pike.subscribe(\'pike:page\').'}
          </p>

          {shellActive && (
            <div className="flex items-end gap-3 pt-1">
              <div className="space-y-1">
                <p className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">Position</p>
                <div className="flex gap-1">
                  {(['top', 'left'] as const).map((pos) => (
                    <button
                      key={pos}
                      type="button"
                      disabled={save.isPending}
                      onClick={() => save.mutate({ shell_position: pos })}
                      className={cn(
                        'rounded-md border px-2.5 py-1.5 text-xs capitalize transition-colors',
                        portal.shell_position === pos
                          ? 'border-primary bg-primary/10 text-primary font-medium'
                          : 'border-border text-muted-foreground hover:bg-secondary hover:text-foreground',
                      )}
                    >
                      {pos}
                    </button>
                  ))}
                </div>
              </div>
              <div className="space-y-1">
                <p className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                  {portal.shell_position === 'top' ? 'Height' : 'Width'} (px)
                </p>
                <input
                  // Uncontrolled so typing isn't fought by a round-trip, but
                  // re-keyed on the saved value so an out-of-range entry snaps
                  // back to what was actually stored (the reader clamps).
                  key={portal.shell_size}
                  type="number"
                  min={SHELL_SIZE_MIN}
                  max={SHELL_SIZE_MAX}
                  defaultValue={portal.shell_size}
                  disabled={save.isPending}
                  onBlur={(e) => {
                    const next = Number(e.target.value)
                    if (Number.isFinite(next) && next !== portal.shell_size) {
                      save.mutate({ shell_size: next })
                    }
                  }}
                  className="w-24 bg-background border border-border rounded-md px-2 py-1.5 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring"
                />
              </div>
              <p className="text-xs text-muted-foreground pb-1.5">
                {SHELL_SIZE_MIN}–{SHELL_SIZE_MAX}. Default {SHELL_SIZE_DEFAULT}.
              </p>
            </div>
          )}
        </div>

        {/* ── Header controls ────────────────────────────────────────────── */}
        <div className="space-y-2">
          <p className="text-xs font-medium text-foreground">Header controls</p>
          <div className="grid gap-2 sm:grid-cols-2">
            {PORTAL_CHROME_KEYS.map((key) => (
              <label key={key} className="flex items-start gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={portal[key]}
                  disabled={save.isPending}
                  onChange={(e) => saveChrome(key, e.target.checked)}
                  className="h-4 w-4 rounded accent-primary mt-0.5 shrink-0"
                />
                <span className="min-w-0">
                  <span className="block text-sm text-foreground">{CHROME_LABELS[key].label}</span>
                  <span className="block text-xs text-muted-foreground">{CHROME_LABELS[key].hint}</span>
                </span>
              </label>
            ))}
          </div>
        </div>
      </CardContent>
    </Card>
  )
}
