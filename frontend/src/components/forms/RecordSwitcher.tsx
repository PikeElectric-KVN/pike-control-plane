import { useEffect, useMemo, useRef, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { useInfiniteQuery } from '@tanstack/react-query'
import { AlertTriangle, ChevronsUpDown, Plus, Search } from 'lucide-react'

import { tablesApi } from '@/api/tables'
import { Button } from '@/components/ui/button'
import { StatusChip } from '@/components/ui/status-chip'
import { InitialsAvatar, TypedValue } from '@/components/tables/cellDisplay'
import { useDebounced } from '@/hooks/useDebounced'
import type { Field, Table } from '@/types'
import type { RecordPickerConfig } from '@/types/form'
import { cn } from '@/utils/cn'
import { isIdColumn, titleColumn } from '@/utils/recordLabels'
import { looksLowCardinality, resolveColumnLabel, sniffTextKind } from '@/utils/cellDisplay'

/** A row as the picker sees it: any column bag carrying an `id`. Loose on
 *  purpose — the online path hands us `TableRecord`s from the API while the
 *  offline path hands us rows out of the cached corpus. */
type PickerRecord = Record<string, unknown>

const PAGE_SIZE = 25
/** How many columns a result row shows beyond the one it's titled by. */
const DETAIL_COLUMNS = 3

/** Column types that can't be summarised in one line of a picker row. */
const UNSUMMARISABLE = new Set(['file', 'svg', 'rich_text', 'relation', 'multi_select'])

/** The columns worth showing in a result row, in table order: user-facing,
 *  scalar, and not the primary key (the UUID nobody recognises). */
function pickDisplayFields(table: Table | null | undefined, picker?: RecordPickerConfig | null): Field[] {
  if (!table) return []
  const byName = (n: string | null | undefined) =>
    n ? table.fields.find((f) => f.name.toLowerCase() === n.toLowerCase()) : undefined
  // The title column leads, so rows are named the way the record page and
  // link labels name them; id columns (a relationship's FK) never show. A
  // form's record picker (Settings › Record picker) overrides both.
  const title = byName(picker?.title_field) ?? titleColumn(table)
  const configured = (picker?.detail_fields ?? [])
    .map(byName)
    .filter((f): f is Field => !!f && f.id !== title?.id)
  const rest = configured.length
    ? configured
    : table.fields
      .filter((f) => !f.is_system && !isIdColumn(f) && !UNSUMMARISABLE.has(f.field_type) && f.id !== title?.id)
      .sort((a, b) => a.display_order - b.display_order)
  return [...(title ? [title] : []), ...rest].slice(0, DETAIL_COLUMNS + 1)
}

function cellText(record: PickerRecord, field: Field): string {
  const v = record[field.name]
  return v == null ? '' : String(v).trim()
}

/** The value a row is named by: the first display column that's actually
 *  filled in, so a blank Name doesn't leave the row titled by a UUID. */
function titleOf(record: PickerRecord, fields: Field[]): string {
  for (const f of fields) {
    const t = cellText(record, f)
    if (t) return t.slice(0, 60)
  }
  return 'Untitled record'
}

export interface RecordSwitcherProps {
  orgId: string
  tableId: string | undefined
  table: Table | null | undefined
  /** The record currently loaded in the form; null while creating a new one. */
  recordId: string | null
  /** Human label for that record — usually the form's own `recordSummary`. */
  recordLabel?: string
  /** Form has edits that haven't been saved. Switching away loses them, so the
   *  picker asks first instead of silently discarding (which is what the old
   *  search dropdown did). */
  isDirty?: boolean
  onSelect: (recordId: string) => void
  onNew: () => void
  /** Bind ⌘K / Ctrl+K to open. Off by default: a dashboard can mount several
   *  form widgets at once and they would all answer the same chord. */
  hotkey?: boolean
  isOnline?: boolean
  /** Corpus searched client-side while offline, in place of the server query. */
  offlineRecords?: PickerRecord[]
  className?: string
  disabled?: boolean
  /** A small 'Switch record' button instead of the identity card — for a
   *  header that already shows the record's title. */
  compact?: boolean
  /** The form's record picker settings (layout_config.picker). */
  picker?: RecordPickerConfig | null
}

/** Identity-first record picker: a button showing WHICH record is open, which
 *  opens a command palette to change it.
 *
 *  Replaces the always-on search box that used to sit across the top of form
 *  surfaces. That box cost a full row permanently, showed nothing until you
 *  typed, capped silently at five results, rendered them as `column: value`
 *  debug dumps, and threw away unsaved edits on click. */
export function RecordSwitcher({
  orgId,
  tableId,
  table,
  recordId,
  recordLabel,
  isDirty = false,
  onSelect,
  onNew,
  hotkey = false,
  isOnline = true,
  offlineRecords,
  className,
  disabled,
  compact = false,
  picker,
}: RecordSwitcherProps) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const debouncedQuery = useDebounced(query, 250)
  const [activeIdx, setActiveIdx] = useState(0)
  // Set while a destination waits on the unsaved-changes confirmation.
  // `'new'` is the blank-form destination; a string id is a record.
  const [pending, setPending] = useState<string | 'new' | null>(null)
  const listRef = useRef<HTMLDivElement>(null)

  const displayFields = useMemo(() => pickDisplayFields(table, picker), [table, picker])
  const searchFields = picker?.search_fields?.length ? picker.search_fields : undefined

  // Opens with the first page ALREADY loaded — no query term required. On a
  // small table that means the whole record set is one click away, which is
  // the common case a search box handled badly.
  const {
    data, fetchNextPage, hasNextPage, isFetchingNextPage, isLoading,
  } = useInfiniteQuery({
    queryKey: ['record-switcher', tableId, debouncedQuery, searchFields?.join(',') ?? ''],
    queryFn: ({ pageParam }) => tablesApi.listRecords(orgId, tableId!, {
      page: pageParam,
      page_size: PAGE_SIZE,
      search: debouncedQuery || undefined,
      search_fields: searchFields,
    }),
    initialPageParam: 1,
    getNextPageParam: (last, pages) =>
      pages.reduce((n, p) => n + p.items.length, 0) < last.total ? pages.length + 1 : undefined,
    enabled: open && isOnline && !!tableId,
    staleTime: 5_000,
  })

  // Offline the server is unreachable, so filter the prewarmed corpus the same
  // way the server's substring search would.
  const offlineMatches = useMemo(() => {
    if (isOnline || !offlineRecords?.length) return []
    const q = debouncedQuery.toLowerCase()
    if (!q) return offlineRecords.slice(0, PAGE_SIZE)
    // Same columns the server searches: the configured ones, else the shown ones.
    const cols = searchFields ?? displayFields.map((f) => f.name)
    return offlineRecords
      .filter((r) => cols.some((c) => String(r[c] ?? '').toLowerCase().includes(q)))
      .slice(0, PAGE_SIZE)
  }, [isOnline, offlineRecords, debouncedQuery, displayFields, searchFields])

  const rows: PickerRecord[] = useMemo(
    () => (isOnline ? (data?.pages.flatMap((p) => p.items) ?? []) : offlineMatches),
    [isOnline, data, offlineMatches],
  )
  const total = isOnline ? (data?.pages[0]?.total ?? 0) : offlineMatches.length

  // Which detail columns repeat enough to read as chips rather than as text.
  // Same inference the data grid uses, so a Status column looks identical in
  // the picker and in the grid behind it.
  const chipFields = useMemo(() => {
    const out = new Set<string>()
    for (const f of displayFields) {
      const values = rows.map((r) => cellText(r, f))
      if (['select', 'lookup'].includes(f.field_type) || looksLowCardinality(values, rows.length)) {
        out.add(f.name)
      }
    }
    return out
  }, [displayFields, rows])

  useEffect(() => {
    if (!hotkey) return
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setOpen(true)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [hotkey])

  // Clamped in render rather than reset from an effect: the result set shrinks
  // under the highlight whenever a page loads or a search narrows, and a
  // setState-from-effect would re-render every time it did.
  const active = Math.min(activeIdx, Math.max(rows.length - 1, 0))

  // Keep the highlighted row in view during arrow-key navigation.
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>('[data-active="true"]')
      ?.scrollIntoView({ block: 'nearest' })
  }, [active])

  const close = () => { setOpen(false); setQuery(''); setPending(null); setActiveIdx(0) }

  /** Every route out of the picker funnels through here so the dirty guard
   *  can't be bypassed by one of them. */
  const go = (dest: string | 'new') => {
    if (isDirty) { setPending(dest); return }
    if (dest === 'new') onNew()
    else onSelect(dest)
    close()
  }

  const confirmPending = () => {
    if (!pending) return
    if (pending === 'new') onNew()
    else onSelect(pending)
    close()
  }

  const onInputKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (pending) return
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setActiveIdx((i) => Math.min(i + 1, rows.length - 1))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setActiveIdx((i) => Math.max(i - 1, 0))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      const row = rows[active]
      if (row) go(String(row.id))
    }
  }

  const buttonLabel = recordId ? (recordLabel || 'Untitled record') : 'New record'

  return (
    <>
      {compact ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={disabled || !tableId}
          onClick={() => setOpen(true)}
          title={recordId ? 'Switch record' : 'Open a record'}
          className={className}
        >
          <ChevronsUpDown className="h-3.5 w-3.5" />
          {recordId ? 'Switch record' : 'Open record'}
        </Button>
      ) : (
      <button
        type="button"
        disabled={disabled || !tableId}
        onClick={() => setOpen(true)}
        title={recordId ? 'Switch record  (⌘K)' : 'Open a record to edit  (⌘K)'}
        className={cn(
          'group flex min-w-0 max-w-full items-center gap-2 rounded-md border border-border',
          'bg-background px-2 py-1 text-left transition-colors hover:bg-secondary/60',
          'focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring',
          'disabled:pointer-events-none disabled:opacity-50',
          className,
        )}
      >
        {recordId
          ? <InitialsAvatar name={buttonLabel} />
          : <Plus className="h-4 w-4 shrink-0 text-muted-foreground" />}
        <span className="min-w-0 flex-1">
          <span className="block truncate text-xs font-medium text-foreground">{buttonLabel}</span>
          <span className="block text-[10px] leading-tight text-muted-foreground">
            {recordId ? (isDirty ? 'Unsaved changes' : 'Editing') : 'Nothing loaded'}
            {table ? ` · ${table.display_name || table.name}` : ''}
          </span>
        </span>
        <ChevronsUpDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
      </button>
      )}

      <Dialog.Root open={open} onOpenChange={(o) => (o ? setOpen(true) : close())}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-50 bg-black/50 backdrop-blur-sm data-[state=open]:animate-fade-in" />
          <Dialog.Content
            aria-describedby={undefined}
            className="fixed left-1/2 top-[12vh] z-50 flex max-h-[70vh] w-full max-w-xl -translate-x-1/2 flex-col overflow-hidden rounded-lg border border-border bg-card shadow-xl data-[state=open]:animate-modal-in"
          >
            <Dialog.Title className="sr-only">Switch record</Dialog.Title>

            <div className="flex items-center gap-2 border-b border-border px-3">
              <Search className="h-4 w-4 shrink-0 text-muted-foreground" />
              <input
                autoFocus
                value={query}
                onChange={(e) => { setQuery(e.target.value); setActiveIdx(0) }}
                onKeyDown={onInputKeyDown}
                placeholder={`Search ${table ? table.display_name || table.name : 'records'}…`}
                className="flex-1 bg-transparent py-3 text-sm text-foreground outline-none placeholder:text-muted-foreground"
              />
              {total > 0 && (
                <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground">
                  {rows.length} of {total}
                </span>
              )}
            </div>

            {pending ? (
              <div className="flex items-start gap-3 p-4">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-foreground">Discard unsaved changes?</p>
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    This form has edits that were never saved. Opening
                    {pending === 'new' ? ' a blank form' : ' another record'} will lose them.
                  </p>
                  <div className="mt-3 flex gap-2">
                    <Button size="sm" variant="destructive" onClick={confirmPending}>
                      Discard and switch
                    </Button>
                    <Button size="sm" variant="outline" onClick={() => setPending(null)}>
                      Keep editing
                    </Button>
                  </div>
                </div>
              </div>
            ) : (
              <>
                <div ref={listRef} className="min-h-0 flex-1 overflow-y-auto py-1">
                  {isLoading && rows.length === 0 ? (
                    <p className="px-3 py-6 text-center text-xs text-muted-foreground">Loading records…</p>
                  ) : rows.length === 0 ? (
                    <p className="px-3 py-6 text-center text-xs text-muted-foreground">
                      {debouncedQuery
                        ? `No records match “${debouncedQuery}”.`
                        : !isOnline
                          ? 'No offline records cached for this table yet.'
                          : 'This table has no records yet.'}
                    </p>
                  ) : (
                    rows.map((r, i) => {
                      const id = String(r.id)
                      const title = titleOf(r, displayFields)
                      // Details skip whichever column supplied the title, so
                      // the same value never appears twice on one row.
                      const details = displayFields
                        .filter((f) => cellText(r, f) && cellText(r, f).slice(0, 60) !== title)
                        .slice(0, DETAIL_COLUMNS)
                      return (
                        <button
                          key={id}
                          type="button"
                          data-active={i === active}
                          onMouseEnter={() => setActiveIdx(i)}
                          onClick={() => go(id)}
                          className={cn(
                            'flex w-full items-center gap-2.5 px-3 py-2 text-left',
                            i === active && 'bg-secondary/70',
                            id === recordId && 'border-l-2 border-primary pl-[10px]',
                          )}
                        >
                          <InitialsAvatar name={title} className="h-6 w-6 text-[10px]" />
                          <span className="min-w-0 flex-1">
                            <span className="block truncate text-sm text-foreground">{title}</span>
                            {details.length > 0 && (
                              <span className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-1">
                                {details.map((f) => {
                                  const text = cellText(r, f)
                                  const kind = sniffTextKind(text)
                                  return (
                                    <span key={f.id} className="flex min-w-0 items-center gap-1 text-[11px]">
                                      <span className="shrink-0 text-muted-foreground">
                                        {resolveColumnLabel(f)}
                                      </span>
                                      {chipFields.has(f.name)
                                        ? <StatusChip value={text} className="px-1.5 py-0 text-[10px]" />
                                        : kind
                                          ? <TypedValue kind={kind} value={text} className="text-foreground/80" />
                                          : <span className="truncate text-foreground/80">{text.slice(0, 40)}</span>}
                                    </span>
                                  )
                                })}
                              </span>
                            )}
                          </span>
                          {id === recordId && (
                            <span className="shrink-0 text-[10px] font-medium text-primary">Open</span>
                          )}
                        </button>
                      )
                    })
                  )}

                  {isOnline && hasNextPage && (
                    <div className="px-3 py-2">
                      <Button
                        size="sm"
                        variant="outline"
                        className="w-full"
                        isLoading={isFetchingNextPage}
                        onClick={() => void fetchNextPage()}
                      >
                        Load {Math.min(PAGE_SIZE, total - rows.length)} more
                      </Button>
                    </div>
                  )}
                </div>

                <div className="flex items-center justify-between gap-2 border-t border-border px-3 py-2">
                  <span className="hidden text-[10px] text-muted-foreground sm:block">
                    ↑↓ to move · ↵ to open · esc to close
                  </span>
                  <Button size="sm" variant="outline" onClick={() => go('new')}>
                    <Plus className="h-3.5 w-3.5" />
                    New record
                  </Button>
                </div>
              </>
            )}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  )
}
