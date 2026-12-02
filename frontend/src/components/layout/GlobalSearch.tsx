import { useState, useEffect, useRef, useCallback } from 'react'
import { Search, X, Table2, ArrowRight, Check, Loader2 } from 'lucide-react'
import { useParams, useNavigate } from 'react-router-dom'
import { tablesApi, type GlobalSearchResult } from '@/api/tables'
import { cn } from '@/utils/cn'
import { useDebounced as useDebounce } from '@/hooks/useDebounced'

function recordLabel(fields: Record<string, string | null>): string {
  const val = Object.values(fields).find((v) => v && v.trim())
  return val ?? '(empty record)'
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

// Group results by table
function groupByTable(results: GlobalSearchResult[]): Map<string, { name: string; records: GlobalSearchResult[] }> {
  const map = new Map<string, { name: string; records: GlobalSearchResult[] }>()
  for (const r of results) {
    if (!map.has(r.table_id)) map.set(r.table_id, { name: r.table_name, records: [] })
    map.get(r.table_id)!.records.push(r)
  }
  return map
}

interface GlobalSearchProps {
  open: boolean
  onClose: () => void
  /** Override orgId / appId instead of reading from route params */
  orgId?: string
  appId?: string
  /** If provided, called on result selection instead of navigating to the table builder URL */
  onSelect?: (result: GlobalSearchResult) => void
}

export function GlobalSearch({ open, onClose, orgId: orgIdProp, appId: appIdProp, onSelect }: GlobalSearchProps) {
  const params = useParams<{ orgId: string; appId: string }>()
  const orgId = orgIdProp ?? params.orgId
  const appId = appIdProp ?? params.appId
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<GlobalSearchResult[]>([])
  const [loading, setLoading] = useState(false)
  const [activeIdx, setActiveIdx] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)
  const debouncedQuery = useDebounce(query, 250)

  // Focus input when opened
  useEffect(() => {
    if (open) {
      setQuery('')
      setResults([])
      setActiveIdx(0)
      setTimeout(() => inputRef.current?.focus(), 50)
    }
  }, [open])

  // Search on debounced query change
  useEffect(() => {
    if (!debouncedQuery.trim() || !appId || !orgId) {
      setResults([])
      setLoading(false)
      return
    }
    setLoading(true)
    tablesApi.globalSearch(orgId, appId, debouncedQuery)
      .then((data) => { setResults(data); setActiveIdx(0) })
      .catch(() => setResults([]))
      .finally(() => setLoading(false))
  }, [debouncedQuery, appId, orgId])

  // Flat list of results for keyboard nav
  const flatResults = results

  const handleSelect = useCallback((result: GlobalSearchResult) => {
    if (onSelect) {
      onSelect(result)
    } else {
      navigate(`/orgs/${orgId}/tables/${result.table_id}?search=${encodeURIComponent(query)}`)
    }
    onClose()
  }, [navigate, orgId, appId, query, onClose, onSelect])

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') { onClose(); return }
    if (e.key === 'ArrowDown') { e.preventDefault(); setActiveIdx((i) => Math.min(i + 1, flatResults.length - 1)) }
    if (e.key === 'ArrowUp') { e.preventDefault(); setActiveIdx((i) => Math.max(i - 1, 0)) }
    if (e.key === 'Enter' && flatResults[activeIdx]) { handleSelect(flatResults[activeIdx]) }
  }

  if (!open) return null

  const grouped = groupByTable(results)

  return (
    <>
      {/* Backdrop */}
      <div
        className="fixed inset-0 z-40 bg-black/50 backdrop-blur-sm"
        onClick={onClose}
      />

      {/* Modal */}
      <div className="fixed left-1/2 top-1/2 z-50 w-full max-w-4xl -translate-x-1/2 -translate-y-1/2 rounded-xl border border-border bg-popover shadow-2xl">
        {/* Search input */}
        <div className="flex items-center gap-3 px-4 py-3 border-b border-border">
          {loading
            ? <Loader2 className="h-4 w-4 text-muted-foreground shrink-0 animate-spin" />
            : <Search className="h-4 w-4 text-muted-foreground shrink-0" />
          }
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Search records across all tables…"
            className="flex-1 bg-transparent text-sm text-foreground placeholder:text-muted-foreground outline-none"
          />
          {query && (
            <button onClick={() => setQuery('')} className="shrink-0 text-muted-foreground hover:text-foreground">
              <X className="h-4 w-4" />
            </button>
          )}
        </div>

        {/* Results */}
        <div className="max-h-[420px] overflow-y-auto py-1">
          {!query.trim() && (
            <p className="px-4 py-8 text-center text-sm text-muted-foreground">
              Type to search records across all tables in this app
            </p>
          )}

          {query.trim() && !loading && results.length === 0 && (
            <p className="px-4 py-8 text-center text-sm text-muted-foreground">
              No records found for <span className="font-medium text-foreground">"{query}"</span>
            </p>
          )}

          {Array.from(grouped.entries()).map(([tableId, { name, records }]) => (
            <div key={tableId}>
              {/* Table group header */}
              <div className="flex items-center gap-2 px-4 py-1.5 mt-1">
                <Table2 className="h-3 w-3 text-muted-foreground shrink-0" />
                <span className="text-[11px] font-semibold uppercase tracking-widest text-muted-foreground">
                  {name}
                </span>
                <span className="ml-auto text-[10px] text-muted-foreground">{records.length} match{records.length !== 1 ? 'es' : ''}</span>
              </div>

              {/* Records in this table */}
              {records.map((result) => {
                const idx = flatResults.indexOf(result)
                const isActive = idx === activeIdx
                const label = recordLabel(result.fields)
                const subFields = Object.entries(result.fields)
                  .filter(([, v]) => v)
                  .slice(0, 3)

                return (
                  <button
                    key={result.record_id}
                    onClick={() => handleSelect(result)}
                    onMouseEnter={() => setActiveIdx(idx)}
                    className={cn(
                      'w-full flex items-start gap-3 px-4 py-2.5 text-left transition-colors',
                      isActive ? 'bg-primary/10' : 'hover:bg-secondary/60',
                    )}
                  >
                    <div className="flex-1 min-w-0">
                      <p className="text-sm font-medium text-foreground truncate">
                        {highlightMatch(label, query)}
                      </p>
                      {subFields.length > 1 && (
                        <p className="text-xs text-muted-foreground truncate mt-0.5">
                          {subFields.map(([k, v]) => `${k.replace(/_/g, ' ')}: ${v}`).join(' · ')}
                        </p>
                      )}
                    </div>
                    {onSelect
                      ? <Check className={cn('h-3.5 w-3.5 mt-0.5 shrink-0 transition-opacity', isActive ? 'text-primary opacity-100' : 'opacity-0')} />
                      : <ArrowRight className={cn('h-3.5 w-3.5 mt-0.5 shrink-0 transition-opacity', isActive ? 'text-primary opacity-100' : 'opacity-0')} />
                    }
                  </button>
                )
              })}
            </div>
          ))}
        </div>

        {/* Footer */}
        <div className="flex items-center gap-4 px-4 py-2 border-t border-border text-[11px] text-muted-foreground">
          <span><kbd className="font-mono">↑↓</kbd> navigate</span>
          <span><kbd className="font-mono">↵</kbd> {onSelect ? 'select' : 'open table'}</span>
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
