import { useState, useEffect } from 'react'
import { useParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { BookOpen, Plus, Trash2, ChevronDown, ChevronUp, Check, Sparkles, X, Lock } from 'lucide-react'
import { lookupsApi, type LookupDef, type LookupOption, type LookupColumn } from '@/api/lookups'
import { aiApi } from '@/api/ai'
import { Button } from '@/components/ui/button'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { Modal } from '@/components/ui/modal'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import { ColorSwatchPicker, defaultColorForIndex } from '@/components/ui/color-swatch-picker'

// ── Static options editor (multi-column) ──────────────────────────────────────

interface StaticRow {
  value: string
  label: string
  /** Optional "#RRGGBB" status-chip color. Stored alongside the extras on the
   *  option dict, but deliberately NOT one of `extraColumns` — it's a
   *  presentation hint, not a data column the user can rename or map. */
  color?: string
  extras: Record<string, string>
}

/** The leading swatch cell. Unset is a real state — an option with no color
 *  renders as plain text everywhere, so clearing has to stay possible. */
function ColorCell({
  color,
  index,
  canEdit,
  onChange,
}: {
  color?: string
  index: number
  canEdit: boolean
  onChange: (color: string | undefined) => void
}) {
  if (!canEdit) {
    return (
      <div
        className="h-5 w-5 rounded ring-1 ring-border/60"
        style={color ? { backgroundColor: color } : undefined}
      />
    )
  }
  if (!color) {
    return (
      <button
        type="button"
        title="Add a status color"
        onClick={() => onChange(defaultColorForIndex(index))}
        className="flex h-5 w-5 items-center justify-center rounded border border-dashed border-border text-muted-foreground/60 transition-colors hover:border-accent hover:text-accent"
      >
        <Plus className="h-3 w-3" />
      </button>
    )
  }
  return (
    <div className="flex items-center gap-1">
      <ColorSwatchPicker value={color} onChange={onChange} />
      <button
        type="button"
        title="Remove color"
        onClick={() => onChange(undefined)}
        className="text-muted-foreground/50 transition-colors hover:text-destructive"
      >
        <X className="h-3 w-3" />
      </button>
    </div>
  )
}

function StaticOptionsEditor({
  rows,
  extraColumns,
  canEdit,
  onChange,
  onExtraColumnsChange,
}: {
  rows: StaticRow[]
  extraColumns: string[]
  canEdit: boolean
  onChange: (rows: StaticRow[]) => void
  onExtraColumnsChange: (cols: string[]) => void
}) {
  const addRow = () => onChange([
    ...rows,
    {
      value: '',
      label: '',
      // Seed a distinct palette color per row so a new lookup is colorful
      // without anyone having to pick; it can still be cleared.
      color: defaultColorForIndex(rows.length),
      extras: Object.fromEntries(extraColumns.map((c) => [c, ''])),
    },
  ])
  const removeRow = (i: number) => onChange(rows.filter((_, idx) => idx !== i))
  const updateCore = (i: number, field: 'value' | 'label', val: string) => {
    const next = [...rows]
    next[i] = { ...next[i], [field]: val }
    onChange(next)
  }
  const updateColor = (i: number, color: string | undefined) => {
    const next = [...rows]
    next[i] = { ...next[i], color }
    onChange(next)
  }
  const updateExtra = (i: number, col: string, val: string) => {
    const next = [...rows]
    next[i] = { ...next[i], extras: { ...next[i].extras, [col]: val } }
    onChange(next)
  }

  const addColumn = () => {
    const base = 'column'
    let n = extraColumns.length + 1
    let name = `${base}_${n}`
    const taken = new Set(extraColumns)
    while (taken.has(name)) { n += 1; name = `${base}_${n}` }
    onExtraColumnsChange([...extraColumns, name])
  }
  const renameColumn = (idx: number, val: string) => {
    const cleaned = val.trim().toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '')
    if (!cleaned || extraColumns.includes(cleaned)) return
    const oldName = extraColumns[idx]
    onExtraColumnsChange(extraColumns.map((c, i) => i === idx ? cleaned : c))
    // Rekey extras on every row
    onChange(rows.map((r) => {
      const ne: Record<string, string> = { ...r.extras }
      ne[cleaned] = ne[oldName] ?? ''
      delete ne[oldName]
      return { ...r, extras: ne }
    }))
  }
  const removeColumn = (idx: number) => {
    const oldName = extraColumns[idx]
    onExtraColumnsChange(extraColumns.filter((_, i) => i !== idx))
    onChange(rows.map((r) => {
      const ne = { ...r.extras }
      delete ne[oldName]
      return { ...r, extras: ne }
    }))
  }

  // Header column count = 1 (color) + 2 (value, label) + N extras + 1 (delete)
  const gridTemplate = `auto 1fr 1fr ${extraColumns.map(() => '1fr').join(' ')} auto`.trim()

  return (
    <div className="space-y-2">
      {/* Extra-column manager */}
      <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        <span>Columns:</span>
        <span className="rounded border border-border bg-muted/30 px-1.5 py-0.5 font-mono">value</span>
        <span className="rounded border border-border bg-muted/30 px-1.5 py-0.5 font-mono">label</span>
        {extraColumns.map((c, i) => (
          <span key={c} className="flex items-center gap-1 rounded border border-accent/40 bg-accent/5 px-1.5 py-0.5">
            <input
              defaultValue={c}
              onBlur={(e) => { if (e.target.value !== c) renameColumn(i, e.target.value) }}
              disabled={!canEdit}
              className="bg-transparent text-xs font-mono w-24 outline-none focus:underline disabled:opacity-100"
            />
            {canEdit && (
              <button
                onClick={() => removeColumn(i)}
                className="text-muted-foreground/60 hover:text-destructive"
                title="Remove column"
              >
                <Trash2 className="h-3 w-3" />
              </button>
            )}
          </span>
        ))}
        {canEdit && (
          <button
            onClick={addColumn}
            className="flex items-center gap-1 text-accent hover:text-accent/80 transition-colors"
          >
            <Plus className="h-3 w-3" /> Add column
          </button>
        )}
      </div>

      {/* Header row */}
      {rows.length > 0 && (
        <div className="grid gap-2 text-xs text-muted-foreground px-1" style={{ gridTemplateColumns: gridTemplate }}>
          {/* Not listed in the "Columns:" manager above on purpose — color is
              a display setting, not a data column. */}
          <span>color</span>
          <span>value</span>
          <span>label</span>
          {extraColumns.map((c) => <span key={c}>{c}</span>)}
          <span />
        </div>
      )}

      {/* Rows */}
      {rows.map((row, i) => (
        <div key={i} className="grid gap-2 items-center" style={{ gridTemplateColumns: gridTemplate }}>
          <ColorCell color={row.color} index={i} canEdit={canEdit} onChange={(c) => updateColor(i, c)} />
          <Input value={row.value} onChange={(e) => updateCore(i, 'value', e.target.value)} placeholder="e.g. low" className="h-8 text-sm" disabled={!canEdit} />
          <Input value={row.label} onChange={(e) => updateCore(i, 'label', e.target.value)} placeholder="e.g. Low" className="h-8 text-sm" disabled={!canEdit} />
          {extraColumns.map((c) => (
            <Input
              key={c}
              value={row.extras[c] ?? ''}
              onChange={(e) => updateExtra(i, c, e.target.value)}
              placeholder={c}
              className="h-8 text-sm"
              disabled={!canEdit}
            />
          ))}
          {canEdit && (
            <button
              onClick={() => removeRow(i)}
              className="text-muted-foreground hover:text-destructive transition-colors"
            >
              <Trash2 className="h-4 w-4" />
            </button>
          )}
        </div>
      ))}
      {canEdit && (
        <Button variant="ghost" size="sm" onClick={addRow} className="text-accent">
          <Plus className="h-4 w-4 mr-1" /> Add option
        </Button>
      )}
    </div>
  )
}

// ── SQL resolve preview ───────────────────────────────────────────────────────

/** Runs the SQL the user is currently editing (no save required) via the
 *  preview endpoint. Earlier this read the SAVED lookup, which meant editing
 *  the SQL then clicking "Test query" returned stale results until the user
 *  saved. Now the test always reflects the unsaved textarea state.
 *
 *  Value/label aren't configured for SQL lookups — the resolver uses the first
 *  result column as the value and the second as the label. */
function SqlPreview({
  appId,
  sqlQuery,
}: {
  appId: string
  sqlQuery: string
}) {
  const [data, setData] = useState<LookupOption[] | null>(null)
  const [queryError, setQueryError] = useState<string | null>(null)
  const test = useMutation({
    mutationFn: () => lookupsApi.previewSql(appId, { sql_query: sqlQuery }),
    onSuccess: (rows) => { setData(rows); setQueryError(null) },
    onError: (err: any) => {
      setData(null)
      setQueryError(err?.response?.data?.error?.message ?? err?.message ?? 'SQL query failed.')
    },
  })

  // Clear stale results whenever the SQL changes so the displayed table
  // isn't mistaken for the current SQL's output.
  useEffect(() => { setData(null); setQueryError(null) }, [sqlQuery])

  // Discover the full column set across all returned rows
  const extraCols = data && data.length > 0
    ? Array.from(new Set(data.flatMap((opt: LookupOption) => Object.keys(opt.extras ?? {}))))
    : []
  const cols = ['value', 'label', ...extraCols]
  const colTemplate = cols.map(() => '1fr').join(' ')

  return (
    <div className="space-y-2">
      <Button
        variant="outline"
        size="sm"
        onClick={() => test.mutate()}
        disabled={test.isPending || !sqlQuery.trim()}
      >
        {test.isPending ? 'Testing…' : 'Test query'}
      </Button>
      {queryError && (
        <p className="text-xs text-destructive rounded border border-destructive/30 bg-destructive/10 px-3 py-2">{queryError}</p>
      )}
      {data && (
        <div className="rounded border border-border text-sm overflow-hidden">
          <div className="grid bg-surface-raised px-3 py-1 text-xs text-muted-foreground font-medium" style={{ gridTemplateColumns: colTemplate }}>
            {cols.map((c) => <span key={c} className="truncate font-mono">{c}</span>)}
          </div>
          {data.slice(0, 5).map((opt: LookupOption, i) => (
            <div key={i} className="grid px-3 py-1 border-t border-border" style={{ gridTemplateColumns: colTemplate }}>
              <span className="truncate text-muted-foreground">{opt.value}</span>
              <span className="truncate">{opt.label}</span>
              {extraCols.map((c) => (
                <span key={c} className="truncate text-muted-foreground/80">{String((opt.extras ?? {})[c] ?? '')}</span>
              ))}
            </div>
          ))}
          {data.length === 0 && (
            <div className="px-3 py-2 text-muted-foreground text-xs">No results</div>
          )}
          {data.length > 0 && extraCols.length > 0 && (
            <div className="px-3 py-1 text-[11px] text-muted-foreground/70 border-t border-border bg-surface-raised">
              {extraCols.length} extra column{extraCols.length !== 1 ? 's' : ''} detected. They'll be available for auto-populate when you reference this lookup from a field.
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ── AI assistant for generating lookup SQL ────────────────────────────────────

function LookupAIAssistant({
  appId,
  onSqlGenerated,
}: {
  appId: string
  onSqlGenerated: (sql: string, columns: string[]) => void
}) {
  const [open, setOpen] = useState(false)
  const [prompt, setPrompt] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [preview, setPreview] = useState<{ sql: string; columns: string[]; rowCount: number } | null>(null)

  const generate = useMutation({
    mutationFn: () => aiApi.query(appId, prompt.trim()),
    onSuccess: (data) => {
      if (data.error) {
        setError(data.error)
        setPreview(null)
        return
      }
      setError(null)
      setPreview({ sql: data.sql, columns: data.columns ?? [], rowCount: data.row_count ?? 0 })
      onSqlGenerated(data.sql, data.columns ?? [])
    },
    onError: (err: { message?: string }) => {
      setError(err?.message ?? 'AI generation failed.')
      setPreview(null)
    },
  })

  if (!open) {
    return (
      <Button
        variant="ghost"
        size="sm"
        onClick={() => setOpen(true)}
        className="text-accent border border-accent/40 hover:bg-accent/10"
      >
        <Sparkles className="h-3.5 w-3.5" />
        Ask AI to write the SQL
      </Button>
    )
  }

  return (
    <div className="rounded-md border border-accent/30 bg-accent/5 p-3 space-y-2">
      <div className="flex items-center gap-2">
        <Sparkles className="h-3.5 w-3.5 text-accent shrink-0" />
        <span className="text-xs font-medium text-accent">Ask AI</span>
        <button
          onClick={() => { setOpen(false); setPrompt(''); setError(null); setPreview(null) }}
          className="ml-auto text-muted-foreground hover:text-foreground"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
      <div className="flex gap-2">
        <input
          value={prompt}
          onChange={(e) => { setPrompt(e.target.value); setError(null) }}
          onKeyDown={(e) => { if (e.key === 'Enter' && prompt.trim()) { e.preventDefault(); generate.mutate() } }}
          placeholder='e.g. "all active customers in California with email"'
          className="flex-1 bg-background border border-border rounded-md px-3 py-1.5 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-accent"
          autoFocus
        />
        <Button
          size="sm"
          onClick={() => generate.mutate()}
          isLoading={generate.isPending}
          disabled={!prompt.trim()}
        >
          <Sparkles className="h-3.5 w-3.5" />
          Generate
        </Button>
      </div>
      {error && <p className="text-xs text-destructive">{error}</p>}
      {preview && !error && (
        <p className="text-[11px] text-muted-foreground">
          ✓ Generated. {preview.rowCount} row{preview.rowCount !== 1 ? 's' : ''} returned · columns:{' '}
          {preview.columns.map((c) => (
            <code key={c} className="font-mono bg-muted/40 rounded px-1 py-0.5 mx-0.5">{c}</code>
          ))}
          {preview.columns.length >= 2 && (
            <span className="block mt-1">
              The first column (<code className="font-mono">{preview.columns[0]}</code>) is used as the value and the second (<code className="font-mono">{preview.columns[1]}</code>) as the label.
            </span>
          )}
        </p>
      )}
    </div>
  )
}


// ── Inline lookup editor card ─────────────────────────────────────────────────

function LookupCard({
  lookup,
  orgId,
  appId,
  onDelete,
}: {
  lookup: LookupDef
  orgId: string
  appId: string
  onDelete: () => void
}) {
  const qc = useQueryClient()
  const { can } = useAppPermissions(appId)
  const isSystem = !!lookup.is_system || lookup.description === '__system:roles__'
  // Lookup lists are org-wide (like tables): lists created in another app are
  // usable here but edited from the app that owns them.
  const isShared = !!lookup.app_id && lookup.app_id !== appId
  const canEdit = can('lookup', 'edit') && !isSystem && !isShared
  const canDelete = can('lookup', 'delete') && !isSystem && !isShared

  const [open, setOpen] = useState(false)
  const [saved, setSaved] = useState(false)
  const [name, setName] = useState(lookup.name)
  const [description, setDescription] = useState(lookup.description ?? '')
  const [lookupType, setLookupType] = useState<'static' | 'sql'>(lookup.lookup_type)

  // Derive extra column names + per-row extras from any keys on the options
  // dicts beyond the canonical {value, label}. Order is preserved by first
  // appearance across rows, then merged with stored `columns` metadata.
  // `color` is reserved: it rides along on the option dict but is edited by the
  // swatch, so it must never surface as a renameable extra column.
  const RESERVED_OPTION_KEYS = ['value', 'label', 'color']
  const initialExtraCols: string[] = (() => {
    const seen = new Set<string>()
    const ordered: string[] = []
    for (const o of lookup.options ?? []) {
      for (const k of Object.keys(o)) {
        if (RESERVED_OPTION_KEYS.includes(k)) continue
        if (!seen.has(k)) { seen.add(k); ordered.push(k) }
      }
    }
    // Augment with any columns metadata the user authored
    for (const c of lookup.columns ?? []) {
      if (c.name && !seen.has(c.name) && !RESERVED_OPTION_KEYS.includes(c.name)) {
        seen.add(c.name); ordered.push(c.name)
      }
    }
    return ordered
  })()

  const [staticRows, setStaticRows] = useState<StaticRow[]>(
    (lookup.options ?? []).map((o) => {
      const extras: Record<string, string> = {}
      for (const k of Object.keys(o)) {
        if (RESERVED_OPTION_KEYS.includes(k)) continue
        extras[k] = o[k] == null ? '' : String(o[k])
      }
      return {
        value: String(o.value ?? ''),
        label: String(o.label ?? ''),
        color: o.color ? String(o.color) : undefined,
        extras,
      }
    })
  )
  const [extraColumns, setExtraColumns] = useState<string[]>(initialExtraCols)
  const [sqlQuery, setSqlQuery] = useState(lookup.sql_query ?? '')

  const updateMutation = useMutation({
    mutationFn: () => {
      // Flatten static rows to {value, label, color?, ...extras}. `color` is
      // only written when set, so an uncolored lookup stays byte-identical to
      // what it was before and keeps rendering as plain text.
      const flatOptions = staticRows.map((r) => ({
        value: r.value,
        label: r.label,
        ...(r.color ? { color: r.color } : {}),
        ...r.extras,
      }))
      // Build columns metadata: for static, list the extra columns;
      // for SQL, columns are auto-detected on resolve so we leave it as-is
      // unless the user has explicit extras on a static lookup.
      const columnsMeta: LookupColumn[] | undefined =
        lookupType === 'static' && extraColumns.length > 0
          ? extraColumns.map((c) => ({ name: c, label: c }))
          : undefined

      return lookupsApi.update(lookup.id, {
        name,
        description: description || undefined,
        lookup_type: lookupType,
        options: lookupType === 'static' ? flatOptions : undefined,
        sql_query: lookupType === 'sql' ? sqlQuery : undefined,
        columns: columnsMeta,
      })
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['lookups', orgId, appId] })
      setOpen(false)
      setSaved(true)
      setTimeout(() => setSaved(false), 2500)
    },
  })

  const typeBadge =
    lookup.lookup_type === 'static'
      ? 'Static'
      : 'SQL'

  const subtitle =
    lookup.lookup_type === 'static'
      ? `${(lookup.options ?? []).length} option(s)`
      : lookup.sql_query
        ? lookup.sql_query.slice(0, 60) + (lookup.sql_query.length > 60 ? '…' : '')
        : 'No query set'

  return (
    <div className="rounded-lg border border-border bg-surface overflow-hidden">
      {/* Card header */}
      <div
        className="flex items-center gap-3 px-4 py-3 cursor-pointer hover:bg-surface-raised transition-colors"
        onClick={() => setOpen((o) => !o)}
      >
        <BookOpen className="h-4 w-4 text-accent shrink-0" />
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <span className="font-medium text-sm truncate">{lookup.name}</span>
            <span className="text-xs bg-surface-raised border border-border px-1.5 py-0.5 rounded text-muted-foreground">
              {typeBadge}
            </span>
            {isSystem && (
              <span className="flex items-center gap-1 text-xs border border-warning/40 bg-warning/10 text-warning px-1.5 py-0.5 rounded">
                <Lock className="h-3 w-3" /> System
              </span>
            )}
            {isShared && (
              <span
                className="text-xs border border-border bg-muted/30 text-muted-foreground px-1.5 py-0.5 rounded"
                title="Lookup lists are shared across the organization. Edit it from the app that created it."
              >
                From {lookup.app_name || 'another app'}
              </span>
            )}
          </div>
          <p className="text-xs text-muted-foreground truncate mt-0.5">{subtitle}</p>
        </div>
        {saved && (
          <span className="flex items-center gap-1 text-xs text-success shrink-0">
            <Check className="h-3.5 w-3.5" /> Saved
          </span>
        )}
        {open ? (
          <ChevronUp className="h-4 w-4 text-muted-foreground shrink-0" />
        ) : (
          <ChevronDown className="h-4 w-4 text-muted-foreground shrink-0" />
        )}
      </div>

      {/* Inline editor */}
      {open && (
        <div className="border-t border-border px-4 py-4 space-y-4 bg-background">
          {isSystem && (
            <div className="flex items-start gap-2 rounded-md border border-warning/30 bg-warning/5 px-3 py-2 text-xs text-warning">
              <Lock className="h-3.5 w-3.5 shrink-0 mt-0.5" />
              <span>
                This lookup is system-managed. Options are kept in sync automatically with your roles.
                To add or remove options, manage from <strong>Roles</strong>.
              </span>
            </div>
          )}
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="text-xs text-muted-foreground mb-1 block">Name</label>
              <Input value={name} onChange={(e) => setName(e.target.value)} disabled={!canEdit} />
            </div>
            <div>
              <label className="text-xs text-muted-foreground mb-1 block">Description</label>
              <Input
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Optional"
                disabled={!canEdit}
              />
            </div>
          </div>

          {/* Type toggle */}
          <div>
            <label className="text-xs text-muted-foreground mb-1 block">Type</label>
            <div className="flex gap-2">
              {(['static', 'sql'] as const).map((t) => (
                <button
                  key={t}
                  onClick={() => canEdit && setLookupType(t)}
                  className={`px-3 py-1 rounded text-sm border transition-colors ${
                    lookupType === t
                      ? 'border-accent bg-accent/10 text-accent'
                      : 'border-border text-muted-foreground hover:text-foreground'
                  }`}
                >
                  {t === 'static' ? 'Static' : 'SQL'}
                </button>
              ))}
            </div>
          </div>

          {lookupType === 'static' ? (
            <div>
              <label className="text-xs text-muted-foreground mb-2 block">Options</label>
              <StaticOptionsEditor
                rows={staticRows}
                extraColumns={extraColumns}
                canEdit={canEdit}
                onChange={setStaticRows}
                onExtraColumnsChange={setExtraColumns}
              />
            </div>
          ) : (
            <div className="space-y-3">
              {canEdit && (
                <LookupAIAssistant
                  appId={appId}
                  onSqlGenerated={(sql) => setSqlQuery(sql)}
                />
              )}
              <div>
                <label className="text-xs text-muted-foreground mb-1 block">
                  SQL query — use curly braces for table names (e.g. <code className="text-accent">{'{table_name}'}</code>)
                </label>
                <Textarea
                  value={sqlQuery}
                  onChange={(e) => setSqlQuery(e.target.value)}
                  placeholder="SELECT id, name FROM {customers} ORDER BY name"
                  className="font-mono text-sm"
                  rows={3}
                  disabled={!canEdit}
                />
              </div>
              <p className="text-[11px] text-muted-foreground">
                The query's first column is used as the stored value and the second as the displayed label — order your <code className="font-mono">SELECT</code> accordingly.
              </p>
              <SqlPreview appId={appId} sqlQuery={sqlQuery} />
            </div>
          )}

          {(canEdit || canDelete) && (
            <div className="flex justify-between pt-2">
              {canDelete ? (
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-destructive hover:text-destructive"
                  onClick={onDelete}
                >
                  <Trash2 className="h-4 w-4 mr-1" /> Delete
                </Button>
              ) : <span />}
              {canEdit && (
                <Button
                  size="sm"
                  onClick={() => updateMutation.mutate()}
                  disabled={updateMutation.isPending}
                >
                  {updateMutation.isPending ? 'Saving…' : 'Save'}
                </Button>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ── Main page ─────────────────────────────────────────────────────────────────

export function LookupListPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { can } = useAppPermissions(appId)
  const qc = useQueryClient()

  const [showCreate, setShowCreate] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<LookupDef | null>(null)

  // New lookup form state
  const [newName, setNewName] = useState('')
  const [newType, setNewType] = useState<'static' | 'sql'>('static')

  const { data: lookups = [], isLoading } = useQuery({
    queryKey: ['lookups', orgId, appId],
    queryFn: () => lookupsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const createMutation = useMutation({
    mutationFn: () =>
      lookupsApi.create(orgId!, appId!, {
        name: newName.trim(),
        lookup_type: newType,
        options: newType === 'static' ? [] : undefined,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['lookups', orgId, appId] })
      setShowCreate(false)
      setCreateError(null)
      setNewName('')
      setNewType('static')
    },
    onError: (err: any) => {
      setCreateError(err?.response?.data?.detail ?? 'Failed to create. You may not have permission.')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => lookupsApi.delete(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['lookups', orgId, appId] })
      setDeleteTarget(null)
    },
  })

  return (
    <div>
      <PageHeader
        title="Lookups"
        description="Reusable dropdown lists you can attach to table fields and forms."
        actions={
          can('lookup', 'create') ? (
            <Button onClick={() => setShowCreate(true)}>
              <Plus className="h-4 w-4 mr-2" /> New Lookup
            </Button>
          ) : undefined
        }
      />

      <div className="p-6 space-y-3">
        {isLoading && (
          <div className="space-y-3">
            {[1, 2, 3].map((i) => (
              <div key={i} className="h-16 rounded-lg bg-surface animate-pulse" />
            ))}
          </div>
        )}

        {!isLoading && lookups.length === 0 && (
          <EmptyState
            icon={BookOpen}
            title="No lookups yet"
            description="Create a lookup to define reusable dropdown options for your tables and forms."
          />
        )}

        {lookups.map((lookup) => (
          <LookupCard
            key={lookup.id}
            lookup={lookup}
            orgId={orgId!}
            appId={appId!}
            onDelete={() => setDeleteTarget(lookup)}
          />
        ))}
      </div>

      {/* Create modal */}
      <Modal open={showCreate} onClose={() => { setShowCreate(false); setCreateError(null) }} title="New Lookup">
        <div className="space-y-4 p-4">
          <div>
            <label className="text-xs text-muted-foreground mb-1 block">Name</label>
            <Input
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="e.g. Priority"
              autoFocus
            />
          </div>
          <div>
            <label className="text-xs text-muted-foreground mb-1 block">Type</label>
            <div className="flex gap-2">
              {(['static', 'sql'] as const).map((t) => (
                <button
                  key={t}
                  onClick={() => setNewType(t)}
                  className={`px-3 py-1 rounded text-sm border transition-colors ${
                    newType === t
                      ? 'border-accent bg-accent/10 text-accent'
                      : 'border-border text-muted-foreground hover:text-foreground'
                  }`}
                >
                  {t === 'static' ? 'Static (hardcoded)' : 'SQL (dynamic)'}
                </button>
              ))}
            </div>
          </div>
          {createError && <p className="text-sm text-destructive">{createError}</p>}
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={() => { setShowCreate(false); setCreateError(null) }}>Cancel</Button>
            <Button
              onClick={() => createMutation.mutate()}
              disabled={!newName.trim() || createMutation.isPending}
            >
              {createMutation.isPending ? 'Creating…' : 'Create'}
            </Button>
          </div>
        </div>
      </Modal>

      {/* Delete confirm modal */}
      <Modal
        open={!!deleteTarget}
        onClose={() => setDeleteTarget(null)}
        title="Delete Lookup"
      >
        <div className="p-4 space-y-4">
          <p className="text-sm text-muted-foreground">
            Delete <strong className="text-foreground">{deleteTarget?.name}</strong>? Fields using this
            lookup will show an empty dropdown.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setDeleteTarget(null)}>Cancel</Button>
            <Button
              variant="destructive"
              onClick={() => deleteTarget && deleteMutation.mutate(deleteTarget.id)}
              disabled={deleteMutation.isPending}
            >
              {deleteMutation.isPending ? 'Deleting…' : 'Delete'}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
