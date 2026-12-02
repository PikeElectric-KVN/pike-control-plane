import { useState, useEffect, useRef, useMemo, useCallback } from 'react'
import { Search, X, LayoutDashboard, FileText, ArrowRight, LayoutGrid } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import type { SnapshotDashboard } from '@/api/publishing'
import type { TabDef, RowDef, WidgetDef } from '@/pages/dashboards/DashboardBuilderPage'
import { cn } from '@/utils/cn'

type HitKind = 'page' | 'tab' | 'widget'

interface SearchHit {
  kind: HitKind
  pageId: string
  pageName: string
  tabId?: string
  tabLabel?: string
  widgetId?: string
  widgetTitle?: string
}

/** Widget types that are pure decoration — a rule, some whitespace, a logo.
 *  Indexing their titles would fill results with things a visitor can't
 *  meaningfully "go to". */
const UNSEARCHABLE_WIDGETS = new Set(['divider', 'spacer', 'image'])

/** What a widget is findable by, or '' when it shouldn't be indexed at all.
 *  A text widget's copy IS the page's content, so it's indexed even though the
 *  widget carries no title. */
function searchLabel(w: WidgetDef): string {
  if (UNSEARCHABLE_WIDGETS.has(w.type)) return ''
  if (w.type === 'text') {
    const copy = (w.config?.text ?? '').trim().replace(/\s+/g, ' ')
    return copy.length > 120 ? `${copy.slice(0, 120)}…` : copy
  }
  return w.title ?? ''
}

function highlightMatch(text: string, query: string): React.ReactNode {
  if (!query) return text
  const idx = text.toLowerCase().indexOf(query.toLowerCase())
  if (idx === -1) return text
  return (
    <>
      {text.slice(0, idx)}
      <mark className="bg-primary/20 text-primary rounded-sm px-0.5">{text.slice(idx, idx + query.length)}</mark>
      {text.slice(idx + query.length)}
    </>
  )
}

interface PublishedSearchProps {
  open: boolean
  onClose: () => void
  orgId?: string
  appId?: string
  pages: SnapshotDashboard[]
}

export function PublishedSearch({ open, onClose, orgId, appId, pages }: PublishedSearchProps) {
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const [activeIdx, setActiveIdx] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (open) {
      setQuery('')
      setActiveIdx(0)
      setTimeout(() => inputRef.current?.focus(), 50)
    }
  }, [open])

  // Build a flat list of search candidates: each page, each tab (if >1), each widget on each tab
  const candidates: SearchHit[] = useMemo(() => {
    const out: SearchHit[] = []
    for (const page of pages) {
      out.push({ kind: 'page', pageId: page.id, pageName: page.name })
      const layout = page.layout as { tabs?: TabDef[] } | undefined
      const tabs = layout?.tabs ?? []
      const multiTab = tabs.length > 1
      for (const tab of tabs) {
        if (multiTab) {
          out.push({ kind: 'tab', pageId: page.id, pageName: page.name, tabId: tab.id, tabLabel: tab.label })
        }
        // Widgets live in tab.rows[].cells[].widget OR (legacy) tab.widgets
        const widgets: WidgetDef[] = []
        for (const row of (tab.rows ?? []) as RowDef[]) {
          for (const cell of row.cells ?? []) {
            if (cell.widget) widgets.push(cell.widget)
          }
        }
        for (const w of tab.widgets ?? []) widgets.push(w)
        for (const w of widgets) {
          const label = searchLabel(w)
          if (!label) continue
          out.push({
            kind: 'widget',
            pageId: page.id,
            pageName: page.name,
            tabId: multiTab ? tab.id : undefined,
            tabLabel: multiTab ? tab.label : undefined,
            widgetId: w.id,
            widgetTitle: label,
          })
        }
      }
    }
    return out
  }, [pages])

  const results: SearchHit[] = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return []
    return candidates.filter((c) => {
      if (c.kind === 'widget') return c.widgetTitle!.toLowerCase().includes(q)
      if (c.kind === 'tab') return c.tabLabel!.toLowerCase().includes(q)
      return c.pageName.toLowerCase().includes(q)
    })
  }, [candidates, query])

  const handleSelect = useCallback((hit: SearchHit) => {
    if (!orgId || !appId) return
    const params = new URLSearchParams()
    if (hit.tabId) params.set('tab', hit.tabId)
    if (hit.widgetId) params.set('widget', hit.widgetId)
    const qs = params.toString()
    const url = `/published/${orgId}/${appId}/${hit.pageId}` + (qs ? `?${qs}` : '')
    navigate(url)
    onClose()
  }, [navigate, orgId, appId, onClose])

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') { onClose(); return }
    if (e.key === 'ArrowDown') { e.preventDefault(); setActiveIdx((i) => Math.min(i + 1, results.length - 1)) }
    if (e.key === 'ArrowUp') { e.preventDefault(); setActiveIdx((i) => Math.max(i - 1, 0)) }
    if (e.key === 'Enter' && results[activeIdx]) { handleSelect(results[activeIdx]) }
  }

  if (!open) return null

  return (
    <>
      <div className="fixed inset-0 z-40 bg-black/50 backdrop-blur-sm" onClick={onClose} />

      <div className="fixed left-1/2 top-1/2 z-50 w-full max-w-2xl -translate-x-1/2 -translate-y-1/2 rounded-xl border border-border bg-popover shadow-2xl">
        <div className="flex items-center gap-3 px-4 py-3 border-b border-border">
          <Search className="h-4 w-4 text-muted-foreground shrink-0" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => { setQuery(e.target.value); setActiveIdx(0) }}
            onKeyDown={handleKeyDown}
            placeholder="Search pages, sections, and components…"
            className="flex-1 bg-transparent text-sm text-foreground placeholder:text-muted-foreground outline-none"
          />
          {query && (
            <button onClick={() => setQuery('')} className="shrink-0 text-muted-foreground hover:text-foreground">
              <X className="h-4 w-4" />
            </button>
          )}
        </div>

        <div className="max-h-[420px] overflow-y-auto py-1">
          {!query.trim() && (
            <p className="px-4 py-8 text-center text-sm text-muted-foreground">
              Type to search pages, sections, and components in this app
            </p>
          )}

          {query.trim() && results.length === 0 && (
            <p className="px-4 py-8 text-center text-sm text-muted-foreground">
              No matches for <span className="font-medium text-foreground">"{query}"</span>
            </p>
          )}

          {results.map((hit, idx) => {
            const isActive = idx === activeIdx
            const Icon = hit.kind === 'widget' ? LayoutGrid : hit.kind === 'tab' ? FileText : LayoutDashboard
            const primary = hit.kind === 'widget' ? hit.widgetTitle! : hit.kind === 'tab' ? hit.tabLabel! : hit.pageName
            const secondary = hit.kind === 'widget'
              ? `in ${hit.pageName}${hit.tabLabel ? ' › ' + hit.tabLabel : ''}`
              : hit.kind === 'tab'
                ? `in ${hit.pageName}`
                : null
            return (
              <button
                key={`${hit.pageId}:${hit.tabId ?? '_'}:${hit.widgetId ?? hit.kind}`}
                onClick={() => handleSelect(hit)}
                onMouseEnter={() => setActiveIdx(idx)}
                className={cn(
                  'w-full flex items-center gap-3 px-4 py-2.5 text-left transition-colors',
                  isActive ? 'bg-primary/10' : 'hover:bg-secondary/60',
                )}
              >
                <Icon className={cn('h-4 w-4 shrink-0', hit.kind === 'page' ? 'text-primary' : 'text-muted-foreground')} />
                <div className="flex-1 min-w-0">
                  <p className="text-sm font-medium text-foreground truncate">
                    {highlightMatch(primary, query)}
                  </p>
                  {secondary && (
                    <p className="text-xs text-muted-foreground truncate mt-0.5">{secondary}</p>
                  )}
                </div>
                <ArrowRight className={cn('h-3.5 w-3.5 shrink-0 transition-opacity', isActive ? 'text-primary opacity-100' : 'opacity-0')} />
              </button>
            )
          })}
        </div>

        <div className="flex items-center gap-4 px-4 py-2 border-t border-border text-[11px] text-muted-foreground">
          <span><kbd className="font-mono">↑↓</kbd> navigate</span>
          <span><kbd className="font-mono">↵</kbd> open</span>
          <span><kbd className="font-mono">Esc</kbd> close</span>
          <span className="ml-auto">
            <kbd className="font-mono">{navigator.platform.includes('Mac') ? '⌘' : 'Ctrl'}</kbd>
            <kbd className="font-mono ml-0.5">K</kbd> to toggle
          </span>
        </div>
      </div>
    </>
  )
}
