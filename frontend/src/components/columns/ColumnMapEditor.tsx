import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Eye, EyeOff, Plus, X } from 'lucide-react'
import { lookupsApi } from '@/api/lookups'
import { tablesApi } from '@/api/tables'
import { cn } from '@/utils/cn'

export type MapRow = { source: string; target: string; hidden?: boolean }
export type Opt = { value: string; label: string }

export function ColumnMapEditor({
  label, hint, sourceOptions, targetOptions, value, onChange, defaultTarget,
}: {
  label: string
  hint: string
  sourceOptions: Opt[]
  targetOptions: Opt[]
  value: MapRow[]
  onChange: (next: MapRow[]) => void
  defaultTarget?: string
}) {
  const rows = value ?? []
  const update = (i: number, patch: Partial<MapRow>) =>
    onChange(rows.map((r, idx) => (idx === i ? { ...r, ...patch } : r)))
  const selectCls = 'h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary min-w-0 flex-1'
  return (
    <div className="mt-1.5 ml-7 text-xs">
      <label className="text-[10px] uppercase tracking-widest text-muted-foreground block">{label}</label>
      <p className="text-[10px] text-muted-foreground/70 mb-1">{hint}</p>
      <div className="space-y-1">
        {rows.map((r, i) => (
          <div key={i} className={cn('flex items-center gap-1.5', r.hidden && 'opacity-50')}>
            <select value={r.source} onChange={(e) => update(i, { source: e.target.value })} className={selectCls}>
              <option value="">— source column —</option>
              {sourceOptions.map((o) => <option key={o.label} value={o.value}>{o.label}</option>)}
            </select>
            <span className="text-muted-foreground shrink-0">→</span>
            <select value={r.target} onChange={(e) => update(i, { target: e.target.value })} className={selectCls}>
              <option value="">— grid column —</option>
              {targetOptions.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
            <button
              onClick={() => update(i, { hidden: !r.hidden })}
              className={cn('shrink-0', r.hidden ? 'text-warning' : 'text-muted-foreground/60 hover:text-foreground')}
              title={r.hidden ? 'Hidden — treated as unmapped (not pulled in). Click to enable.' : 'Hide this mapping (treat as unmapped)'}
            >
              {r.hidden ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
            </button>
            <button
              onClick={() => onChange(rows.filter((_, idx) => idx !== i))}
              className="shrink-0 text-muted-foreground/60 hover:text-destructive"
              title="Remove mapping"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
        <button
          onClick={() => onChange([...rows, { source: '', target: defaultTarget ?? '' }])}
          className="flex items-center gap-1 text-accent hover:text-accent/80 transition-colors"
        >
          <Plus className="h-3 w-3" /> Add mapping
        </button>
      </div>
    </div>
  )
}

export function LookupColumnMap({
  orgId, lookupId, targetOptions, value, onChange, defaultTarget,
}: {
  orgId: string
  lookupId: string
  targetOptions: Opt[]
  value: MapRow[]
  onChange: (next: MapRow[]) => void
  defaultTarget?: string
}) {
  void orgId
  const { data: def } = useQuery({
    queryKey: ['lookup-def', lookupId],
    queryFn: () => lookupsApi.get(lookupId),
    enabled: !!lookupId,
    staleTime: 60_000,
  })
  const { data: options = [] } = useQuery({
    queryKey: ['lookup-options', lookupId],
    queryFn: () => lookupsApi.resolve(lookupId),
    enabled: !!lookupId,
    staleTime: 60_000,
  })
  const sourceOptions = useMemo<Opt[]>(() => {
    const seen = new Map<string, string>()
    const add = (name?: string | null, label?: string | null) => {
      const n = (name ?? '').trim()
      if (n && !seen.has(n)) seen.set(n, (label && label.trim()) || n)
    }
    add('value')
    add('label')
    for (const c of def?.columns ?? []) add(c.name, c.label)
    for (const o of options) for (const k of Object.keys(o.extras ?? {})) add(k)
    return Array.from(seen, ([value, label]) => ({ value, label }))
  }, [def, options])
  return (
    <ColumnMapEditor
      label="Column mapping (lookup → grid)"
      hint="When a value is picked in this cell, copy each lookup column into the chosen grid column."
      sourceOptions={sourceOptions}
      targetOptions={targetOptions}
      value={value}
      onChange={onChange}
      defaultTarget={defaultTarget}
    />
  )
}

export function RelationColumnMap({
  orgId, relatedTableId, targetOptions, value, onChange, defaultTarget,
}: {
  orgId: string
  relatedTableId: string
  targetOptions: Opt[]
  value: MapRow[]
  onChange: (next: MapRow[]) => void
  defaultTarget?: string
}) {
  const { data: tableInfo } = useQuery({
    queryKey: ['table', relatedTableId],
    queryFn: () => tablesApi.get(orgId, relatedTableId),
    enabled: !!relatedTableId,
    staleTime: 300_000,
  })
  const tableName = tableInfo?.display_name || tableInfo?.name || 'linked table'
  const sourceOptions = useMemo<Opt[]>(
    () => (tableInfo?.fields ?? [])
      .filter((f) => !f.is_system)
      .map((f) => ({ value: f.name, label: f.name })),
    [tableInfo],
  )
  return (
    <ColumnMapEditor
      label={`Column mapping (${tableName} → grid)`}
      hint={`When a ${tableName} record is picked, copy each chosen ${tableName} column into the target grid column.`}
      sourceOptions={sourceOptions}
      targetOptions={targetOptions}
      value={value}
      onChange={onChange}
      defaultTarget={defaultTarget}
    />
  )
}
