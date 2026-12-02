import { useState, useMemo, useEffect, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import * as PopoverPrimitive from '@radix-ui/react-popover'
import { Check, ChevronDown, Search, X } from 'lucide-react'
import { lookupsApi, type LookupOption } from '@/api/lookups'
import { ColorDot, StatusChip } from '@/components/ui/status-chip'
import { cn } from '@/utils/cn'

/** Build a compact one-line summary of a lookup option that surfaces extras
 *  inline so users can see all the columns when picking. */
export function lookupOptionSummary(o: { label: string; extras?: Record<string, unknown> }): string {
  const extras = o.extras ?? {}
  const extraEntries = Object.entries(extras)
    .filter(([, v]) => v != null && String(v).trim() !== '')
    .slice(0, 3)
    .map(([k, v]) => `${k}: ${String(v)}`)
  return extraEntries.length > 0 ? `${o.label} · ${extraEntries.join(' · ')}` : o.label
}

/** Build the searchable text for one option — all extras + label + value
 *  joined into a single lowercased haystack, so a user can type any column's
 *  text and filter to matching rows. */
function optionSearchText(o: LookupOption): string {
  const parts: string[] = [o.label ?? '', o.value ?? '']
  for (const [k, v] of Object.entries(o.extras ?? {})) {
    if (v == null) continue
    parts.push(`${k}:${String(v)}`)
  }
  return parts.join(' ').toLowerCase()
}

/** Inline-grid lookup editor. Pops a searchable picker open as soon as it
 *  mounts (user just clicked into the cell). Picking an option calls
 *  `onSave` and closes; closing via outside-click / Escape calls `onBlur`
 *  so the parent can exit edit mode. */
export function LookupCell({
  value,
  lookupId,
  onSave,
  onBlur,
  onPickedOption,
  displayColumns,
}: {
  value: unknown
  lookupId: string
  onSave: (v: string) => void
  onBlur?: () => void
  /** Fired with the fully-resolved option (value + label + extras) when the
   *  user picks one — used to apply a lookup→grid column mapping. */
  onPickedOption?: (option: LookupOption) => void
  /** When set, the picker shows only these lookup columns per option (e.g. the
   *  mapped columns of a data-grid lookup) instead of every column. */
  displayColumns?: string[]
}) {
  const [open, setOpen] = useState(true)
  const strVal = value == null ? '' : String(value)

  return (
    <div className="w-full h-full px-1 py-1 bg-surface ring-2 ring-inset ring-primary">
      <LookupPickerSelect
        lookupId={lookupId}
        value={strVal}
        onChange={onSave}
        onPickedOption={onPickedOption}
        displayColumns={displayColumns}
        // `open` is wired here so the popover auto-opens on mount and the
        // parent gets notified when it closes (pick or dismiss) — matches
        // the previous native-select autoFocus + onBlur contract.
        autoOpen={open}
        onOpenChange={(o) => {
          setOpen(o)
          if (!o) onBlur?.()
        }}
        className="border-0 bg-transparent focus:ring-0 h-full"
      />
    </div>
  )
}

/** Searchable lookup picker. Built on Radix Popover + a controlled search
 *  input, so the user can filter across every column on the lookup row
 *  (label, value, and all extras). Closed trigger shows just the picked
 *  option's label; opening reveals the search box and the filtered list
 *  with each row's extras inline.
 *
 *  Use in tight spaces (child-table cells, embedded grids) where the caller
 *  wants both a clean rendered value AND fast, type-anywhere search across
 *  the lookup's columns. */
export function LookupPickerSelect({
  lookupId,
  value,
  onChange,
  onPickedOption,
  className,
  autoOpen = false,
  onOpenChange,
  displayColumns,
}: {
  lookupId: string
  value: string
  onChange: (val: string) => void
  /** Fired alongside `onChange` with the fully resolved option (value + label
   *  + extras) so callers can apply live auto-populate / denormalisation
   *  without re-resolving the lookup themselves. */
  onPickedOption?: (option: LookupOption) => void
  className?: string
  /** If true, opens the picker immediately on mount. Used by the inline-grid
   *  editor (`LookupCell`) where the user just clicked into the cell. */
  autoOpen?: boolean
  /** Notifies the caller when the popover open state changes — used by the
   *  inline-grid editor to detect dismissal and exit edit mode. */
  onOpenChange?: (open: boolean) => void
  /** When non-empty, only these `extras` columns are shown per option (e.g. a
   *  data-grid lookup's mapped columns). Unset/empty → show every column. */
  displayColumns?: string[]
}) {
  const { data: options = [] } = useQuery({
    queryKey: ['lookup-options', lookupId],
    queryFn: () => lookupsApi.resolve(lookupId),
    enabled: !!lookupId,
    staleTime: 60_000,
  })

  const [open, setOpenState] = useState(autoOpen)
  const setOpen = (next: boolean) => {
    setOpenState(next)
    onOpenChange?.(next)
  }
  const [query, setQuery] = useState('')
  const searchRef = useRef<HTMLInputElement>(null)

  // Reset search whenever the popover closes — feels less surprising than
  // remembering the last query across opens.
  useEffect(() => {
    if (!open) setQuery('')
    else setTimeout(() => searchRef.current?.focus(), 0)
  }, [open])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return options
    return options.filter((o) => optionSearchText(o).includes(q))
  }, [options, query])

  const selected = options.find((o) => o.value === value) ?? null

  const handlePick = (opt: LookupOption) => {
    onChange(opt.value)
    onPickedOption?.(opt)
    setOpen(false)
  }

  return (
    <PopoverPrimitive.Root open={open} onOpenChange={setOpen}>
      <PopoverPrimitive.Trigger asChild>
        <button
          type="button"
          className={cn(
            'inline-flex h-7 w-full min-w-[80px] items-center justify-between rounded border border-input bg-background px-2 text-xs text-foreground',
            'focus:outline-none focus:ring-1 focus:ring-ring',
            className,
          )}
        >
          <span className="flex items-center gap-1.5 truncate text-left flex-1">
            {selected?.color && <ColorDot color={selected.color} />}
            {selected ? selected.label : <span className="text-muted-foreground">—</span>}
          </span>
          <ChevronDown className="h-3 w-3 text-muted-foreground shrink-0 ml-1" />
        </button>
      </PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          align="start"
          sideOffset={4}
          collisionPadding={8}
          className="z-50 w-[var(--radix-popover-trigger-width)] min-w-[240px] overflow-hidden rounded-md border border-border bg-popover text-popover-foreground shadow-md"
          onOpenAutoFocus={(e) => e.preventDefault()}
        >
          <div className="flex items-center gap-1.5 border-b border-border px-2 py-1.5">
            <Search className="h-3 w-3 text-muted-foreground shrink-0" />
            <input
              ref={searchRef}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search any column…"
              className="flex-1 bg-transparent text-xs text-foreground placeholder:text-muted-foreground outline-none"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                className="text-muted-foreground/60 hover:text-foreground"
                title="Clear"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
          <div
            role="listbox"
            className="overflow-y-auto p-1"
            style={{ maxHeight: 320 }}
          >
            {filtered.length === 0 ? (
              <p className="px-2 py-3 text-center text-[11px] text-muted-foreground italic">
                {query ? 'No matches.' : 'No options.'}
              </p>
            ) : (
              filtered.map((o) => {
                const extras = o.extras ?? {}
                // When the caller passed `displayColumns` (a data-grid lookup's
                // mapped columns) show ONLY those — including the empty case: a
                // lookup with no mapping shows just the option label, not every
                // raw column. `displayColumns` undefined (standalone picker with
                // no mapping concept) still shows all columns.
                const onlyCols = displayColumns ? new Set(displayColumns) : null
                const extraEntries = Object.entries(extras)
                  .filter(([k, v]) => v != null && String(v).trim() !== '' && (!onlyCols || onlyCols.has(k)))
                const isSelected = o.value === value
                return (
                  <button
                    key={o.value}
                    type="button"
                    role="option"
                    aria-selected={isSelected}
                    onClick={() => handlePick(o)}
                    className={cn(
                      'flex w-full items-start gap-2 rounded px-2 py-1.5 text-xs text-left',
                      'hover:bg-accent hover:text-accent-foreground transition-colors',
                      isSelected && 'bg-primary/5',
                    )}
                  >
                    {o.color && <ColorDot color={o.color} className="mt-1" />}
                    <div className="flex flex-col flex-1 min-w-0">
                      <span className="truncate font-medium">{o.label || o.value}</span>
                      {extraEntries.length > 0 && (
                        // Show EVERY column as its own chip that wraps, so all
                        // values (incl. ones a long id would otherwise push off
                        // a single truncated line) stay visible. (PITAI-306)
                        <span className="flex flex-wrap gap-x-2 gap-y-0.5 text-[10px] text-muted-foreground mt-0.5">
                          {extraEntries.map(([k, v]) => (
                            <span key={k} className="max-w-[160px] truncate">
                              <span className="text-muted-foreground/60">{k}:</span> {String(v)}
                            </span>
                          ))}
                        </span>
                      )}
                    </div>
                    {isSelected && <Check className="h-3 w-3 mt-0.5 text-primary shrink-0" />}
                  </button>
                )
              })
            )}
          </div>
          {value && (
            <button
              type="button"
              onClick={() => {
                onChange('')
                setOpen(false)
              }}
              className="w-full border-t border-border px-2 py-1.5 text-left text-[11px] text-muted-foreground hover:bg-muted transition-colors"
            >
              Clear selection
            </button>
          )}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  )
}

/** How a lookup value is drawn — a grid column's "Display" setting.
 *  auto: a chip only when the option has its own color; chip: always a chip
 *  (option color, else a stable color from the value); plain: just the label. */
export type LookupDisplayStyle = 'auto' | 'chip' | 'plain' | string | null | undefined

export function LookupDisplay({ value, lookupId, displayStyle }: { value: unknown; lookupId: string; displayStyle?: LookupDisplayStyle }) {
  const { data: options = [] } = useQuery({
    queryKey: ['lookup-options', lookupId],
    queryFn: () => lookupsApi.resolve(lookupId),
    enabled: !!lookupId,
    staleTime: 60_000,
  })
  const strVal = value == null ? '' : String(value)
  const option = options.find((o) => o.value === strVal)
  const label = option?.label ?? strVal
  if (!label) {
    return (
      <span className="block min-w-[80px]">
        <span className="text-muted-foreground/40 italic text-xs">empty</span>
      </span>
    )
  }
  // Automatic: a chip only when the lookup option actually carries a color —
  // lookups authored before colors existed keep rendering as plain text, so no
  // table turns into chip soup just by upgrading. "Colored chip" forces one
  // (the option's color, else a stable color derived from the value);
  // "Plain text" forces the label.
  const chip = displayStyle === 'chip' || (displayStyle !== 'plain' && !!option?.color)
  return (
    <span className="block min-w-[80px]">
      {chip
        ? <StatusChip value={strVal} label={label} color={option?.color ?? undefined} />
        : label}
    </span>
  )
}

/** A multi-select value is stored as a comma-separated string. Parse it into
 *  the list of selected values (trimmed, de-empty'd). */
function splitMulti(value: unknown): string[] {
  return (value == null ? '' : String(value))
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
}

/** Inline-grid MULTI-select lookup editor — like {@link LookupCell} but lets the
 *  user toggle several options. Selected values are stored as a comma-separated
 *  string. Auto-opens on mount; closing (outside-click / Escape) calls `onBlur`
 *  so the parent can exit edit mode. */
export function MultiLookupCell({
  value,
  lookupId,
  onSave,
  onBlur,
  displayColumns,
}: {
  value: unknown
  lookupId: string
  onSave: (v: string) => void
  onBlur?: () => void
  /** When set, only these lookup columns are shown per option in the picker. */
  displayColumns?: string[]
}) {
  const { data: options = [] } = useQuery({
    queryKey: ['lookup-options', lookupId],
    queryFn: () => lookupsApi.resolve(lookupId),
    enabled: !!lookupId,
    staleTime: 60_000,
  })
  const [open, setOpen] = useState(true)
  const [query, setQuery] = useState('')
  const searchRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!open) setQuery('')
    else setTimeout(() => searchRef.current?.focus(), 0)
  }, [open])

  const selected = useMemo(() => new Set(splitMulti(value)), [value])
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return q ? options.filter((o) => optionSearchText(o).includes(q)) : options
  }, [options, query])

  const toggle = (val: string) => {
    const next = new Set(selected)
    if (next.has(val)) next.delete(val)
    else next.add(val)
    // Preserve the lookup's own option order; append any selected values that
    // aren't in the current option set (defensive — stale/removed options).
    const ordered = options.map((o) => o.value).filter((v) => next.has(v))
    for (const v of next) if (!ordered.includes(v)) ordered.push(v)
    onSave(ordered.join(','))
  }

  const onlyCols = displayColumns && displayColumns.length ? new Set(displayColumns) : null

  return (
    <div className="w-full h-full px-1 py-1 bg-surface ring-2 ring-inset ring-primary">
      <PopoverPrimitive.Root open={open} onOpenChange={(o) => { setOpen(o); if (!o) onBlur?.() }}>
        <PopoverPrimitive.Trigger asChild>
          <button
            type="button"
            className="inline-flex h-7 w-full min-w-[80px] items-center justify-between rounded border border-input bg-background px-2 text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
          >
            <span className="truncate text-left flex-1">
              {selected.size ? `${selected.size} selected` : <span className="text-muted-foreground">—</span>}
            </span>
            <ChevronDown className="h-3 w-3 text-muted-foreground shrink-0 ml-1" />
          </button>
        </PopoverPrimitive.Trigger>
        <PopoverPrimitive.Portal>
          <PopoverPrimitive.Content
            align="start"
            sideOffset={4}
            collisionPadding={8}
            className="z-50 w-[var(--radix-popover-trigger-width)] min-w-[240px] overflow-hidden rounded-md border border-border bg-popover text-popover-foreground shadow-md"
            onOpenAutoFocus={(e) => e.preventDefault()}
          >
            <div className="flex items-center gap-1.5 border-b border-border px-2 py-1.5">
              <Search className="h-3 w-3 text-muted-foreground shrink-0" />
              <input
                ref={searchRef}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search any column…"
                className="flex-1 bg-transparent text-xs text-foreground placeholder:text-muted-foreground outline-none"
              />
              {query && (
                <button type="button" onClick={() => setQuery('')} className="text-muted-foreground/60 hover:text-foreground" title="Clear">
                  <X className="h-3 w-3" />
                </button>
              )}
            </div>
            <div role="listbox" aria-multiselectable className="overflow-y-auto p-1" style={{ maxHeight: 320 }}>
              {filtered.length === 0 ? (
                <p className="px-2 py-3 text-center text-[11px] text-muted-foreground italic">
                  {query ? 'No matches.' : 'No options.'}
                </p>
              ) : (
                filtered.map((o) => {
                  const isSelected = selected.has(o.value)
                  const extraEntries = Object.entries(o.extras ?? {})
                    .filter(([k, v]) => v != null && String(v).trim() !== '' && (!onlyCols || onlyCols.has(k)))
                  return (
                    <button
                      key={o.value}
                      type="button"
                      role="option"
                      aria-selected={isSelected}
                      onClick={() => toggle(o.value)}
                      className={cn(
                        'flex w-full items-start gap-2 rounded px-2 py-1.5 text-xs text-left',
                        'hover:bg-accent hover:text-accent-foreground transition-colors',
                        isSelected && 'bg-primary/5',
                      )}
                    >
                      <span className={cn(
                        'mt-0.5 flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-sm border',
                        isSelected ? 'bg-primary border-primary text-primary-foreground' : 'border-input',
                      )}>
                        {isSelected && <Check className="h-2.5 w-2.5" />}
                      </span>
                      {o.color && <ColorDot color={o.color} className="mt-1" />}
                      <div className="flex flex-col flex-1 min-w-0">
                        <span className="truncate font-medium">{o.label || o.value}</span>
                        {extraEntries.length > 0 && (
                          <span className="flex flex-wrap gap-x-2 gap-y-0.5 text-[10px] text-muted-foreground mt-0.5">
                            {extraEntries.map(([k, v]) => (
                              <span key={k} className="max-w-[160px] truncate">
                                <span className="text-muted-foreground/60">{k}:</span> {String(v)}
                              </span>
                            ))}
                          </span>
                        )}
                      </div>
                    </button>
                  )
                })
              )}
            </div>
            <div className="flex items-center justify-between border-t border-border px-2 py-1.5">
              {selected.size > 0 ? (
                <button type="button" onClick={() => onSave('')} className="text-[11px] text-muted-foreground hover:text-foreground transition-colors">
                  Clear all
                </button>
              ) : <span />}
              <button type="button" onClick={() => setOpen(false)} className="text-[11px] font-medium text-primary hover:underline">
                Done
              </button>
            </div>
          </PopoverPrimitive.Content>
        </PopoverPrimitive.Portal>
      </PopoverPrimitive.Root>
    </div>
  )
}

/** At-rest renderer for a multi-select lookup cell — resolves each stored value
 *  to its lookup label and shows them as chips. */
export function MultiLookupDisplay({ value, lookupId, displayStyle }: { value: unknown; lookupId: string; displayStyle?: LookupDisplayStyle }) {
  const { data: options = [] } = useQuery({
    queryKey: ['lookup-options', lookupId],
    queryFn: () => lookupsApi.resolve(lookupId),
    enabled: !!lookupId,
    staleTime: 60_000,
  })
  const vals = splitMulti(value)
  if (!vals.length) return <span className="text-muted-foreground/40">—</span>
  return (
    <span className="flex flex-wrap gap-1">
      {vals.map((v) => {
        const option = options.find((o) => o.value === v)
        const label = option?.label ?? v
        // Colored options get their own color; uncolored ones keep the
        // original primary-tinted chip rather than falling back to the hash,
        // so a partially-colored lookup doesn't look accidental.
        if (displayStyle === 'plain') {
          return <span key={v} className="text-[12px] max-w-[160px] truncate">{label}</span>
        }
        return option?.color || displayStyle === 'chip' ? (
          <StatusChip key={v} value={v} label={label} color={option?.color ?? undefined} className="max-w-[160px] rounded" />
        ) : (
          <span key={v} className="inline-flex items-center rounded bg-primary/10 text-primary px-1.5 py-0.5 text-[11px] max-w-[160px] truncate">
            {label}
          </span>
        )
      })}
    </span>
  )
}
