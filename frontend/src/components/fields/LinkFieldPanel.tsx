/**
 * "Link" settings in the Edit Field modal — one panel for every column that
 * points at something: a User, a Record in another table, or an option of a
 * Lookup list.
 *
 *   Links to   — user / record in <table> / option of <lookup list>
 *   Shows      — the linked table's column to display (record links)
 *   Default    — "logged-in user" (user links)
 *   Also fill  — copy the linked thing's values into other columns
 *
 * Everything is stored on the field (link_config, default_value,
 * auto_populate). Tables are shared by every app in the org, so the link
 * behaves the same in every grid, form and app, and the server applies the
 * fills on every write path — grids and forms need no per-column wiring.
 */
import { useQuery } from '@tanstack/react-query'
import { Link2, Plus, Trash2 } from 'lucide-react'
import { tablesApi } from '@/api/tables'
import type { LookupDef } from '@/api/lookups'
import type { Field } from '@/types/table'
import type { AutoFillEntry } from '@/utils/formDefaults'
import { LINK_KIND_LABEL, type LinkKind } from '@/utils/links'

const CURRENT_USER = '{{current_user}}'
const USER_SOURCES = [
  { value: 'full_name', label: 'Name' },
  { value: 'email', label: 'Email' },
  { value: 'id', label: 'User ID' },
]

export interface LinkPanelState {
  kind: LinkKind | ''
  tableId: string
  lookupId: string
  displayField: string
}

function lookupSourceOptions(lookup: LookupDef | undefined): Array<{ value: string; label: string }> {
  const out = [{ value: 'value', label: 'Value' }, { value: 'label', label: 'Label' }]
  if (!lookup) return out
  const extra = new Set<string>()
  for (const c of lookup.columns ?? []) if (c?.name) extra.add(c.name)
  for (const o of lookup.options ?? []) {
    for (const k of Object.keys(o)) if (!['value', 'label', 'color'].includes(k)) extra.add(k)
  }
  for (const k of extra) if (k !== 'value' && k !== 'label') out.push({ value: k, label: k })
  return out
}

export function LinkFieldPanel({
  orgId, fieldName, tableFields, tables, lookups,
  link, onLinkChange, kindLocked, targetLocked,
  defaultValue, onDefaultValueChange, autoFill, onAutoFillChange,
}: {
  orgId: string
  fieldName: string
  /** This table's fields (fill targets). */
  tableFields: Field[]
  tables: Array<{ id: string; name: string; display_name?: string | null }>
  lookups: LookupDef[]
  link: LinkPanelState
  onLinkChange: (next: LinkPanelState) => void
  /** The column's storage type already says what it links to (user / lookup
   *  / relation type, or a real foreign key) — kind can't change here. */
  kindLocked: boolean
  /** The link target is set elsewhere (the type's own picker, or a foreign key). */
  targetLocked: boolean
  defaultValue: string
  onDefaultValueChange: (v: string) => void
  autoFill: AutoFillEntry[]
  onAutoFillChange: (next: AutoFillEntry[]) => void
}) {
  const { kind } = link
  const { data: linkedTable } = useQuery({
    queryKey: ['table', link.tableId],
    queryFn: () => tablesApi.get(orgId, link.tableId),
    enabled: kind === 'table' && !!link.tableId,
    staleTime: 60_000,
  })
  const lookup = lookups.find((l) => l.id === link.lookupId)

  const sourceOptions = kind === 'user' ? USER_SOURCES
    : kind === 'lookup' ? lookupSourceOptions(lookup)
    : kind === 'table'
      ? (linkedTable?.fields ?? [])
          .filter((f) => !f.is_system || f.name === 'id')
          .map((f) => ({ value: f.name, label: f.label || f.name }))
      : []
  const targets = tableFields.filter((f) =>
    f.name !== fieldName && !f.is_system && !f.is_primary_key
    && f.field_type !== 'formula' && f.field_type !== 'sequence',
  )
  const defaultsToMe = defaultValue.trim().replace(/\s+/g, '').toLowerCase() === CURRENT_USER
  const rows = autoFill
  const setRow = (idx: number, patch: Partial<AutoFillEntry>) =>
    onAutoFillChange(rows.map((r, i) => (i === idx ? { ...r, ...patch } : r)))
  const selectCls = 'px-2 py-1 text-xs bg-surface border border-border rounded-md text-foreground focus:outline-none focus:ring-1 focus:ring-primary'

  return (
    <div className="border border-border rounded-md p-3 space-y-3">
      <div className="flex items-center gap-2">
        <Link2 className="h-3.5 w-3.5 text-muted-foreground" />
        <p className="text-xs font-medium text-muted-foreground uppercase tracking-wider">Link</p>
      </div>

      <div className="space-y-1.5">
        <label className="text-xs font-medium text-foreground block">Links to</label>
        {kindLocked ? (
          <p className="text-sm text-foreground">{kind ? LINK_KIND_LABEL[kind] : '—'}</p>
        ) : (
          <select
            value={kind}
            onChange={(e) => {
              const next = e.target.value as LinkKind | ''
              onLinkChange({ ...link, kind: next })
              if (next !== kind) onAutoFillChange([])
              if (next !== 'user' && defaultsToMe) onDefaultValueChange('')
            }}
            className={`w-full ${selectCls}`}
          >
            <option value="">Nothing — plain column</option>
            <option value="user">{LINK_KIND_LABEL.user}</option>
            <option value="table">{LINK_KIND_LABEL.table}</option>
            <option value="lookup">{LINK_KIND_LABEL.lookup}</option>
          </select>
        )}
        {kind === 'table' && !targetLocked && (
          <select
            value={link.tableId}
            onChange={(e) => { onLinkChange({ ...link, tableId: e.target.value, displayField: '' }); onAutoFillChange([]) }}
            className={`w-full ${selectCls}`}
          >
            <option value="">— choose a table —</option>
            {tables.map((t) => <option key={t.id} value={t.id}>{t.display_name || t.name}</option>)}
          </select>
        )}
        {kind === 'lookup' && !targetLocked && (
          <select
            value={link.lookupId}
            onChange={(e) => { onLinkChange({ ...link, lookupId: e.target.value }); onAutoFillChange([]) }}
            className={`w-full ${selectCls}`}
          >
            <option value="">— choose a lookup list —</option>
            {lookups.map((l) => (
              <option key={l.id} value={l.id}>{l.name}{l.app_name ? ` (from ${l.app_name})` : ''}</option>
            ))}
          </select>
        )}
        {kind === 'table' && targetLocked && linkedTable && (
          <p className="text-[11px] text-muted-foreground">Records of <span className="text-foreground">{linkedTable.display_name || linkedTable.name}</span></p>
        )}
      </div>

      {kind === 'table' && link.tableId && (
        <div className="space-y-1">
          <label className="text-xs font-medium text-foreground block">Shows</label>
          <select
            value={link.displayField}
            onChange={(e) => onLinkChange({ ...link, displayField: e.target.value })}
            className={`w-full ${selectCls}`}
          >
            <option value="">First text column (default)</option>
            {(linkedTable?.fields ?? []).filter((f) => !f.is_system).map((f) => (
              <option key={f.id} value={f.name}>{f.label || f.name}</option>
            ))}
          </select>
        </div>
      )}

      {kind === 'user' && (
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={defaultsToMe}
            onChange={(e) => onDefaultValueChange(e.target.checked ? CURRENT_USER : '')}
          />
          <span>
            Default to the logged-in user
            <span className="block text-[11px] text-muted-foreground">New records get whoever creates them, unless a user is picked.</span>
          </span>
        </label>
      )}

      {kind && (
        <div className="space-y-1.5">
          <p className="text-xs font-medium text-foreground">Also fill</p>
          {rows.length === 0 && (
            <p className="text-[11px] text-muted-foreground italic">
              Copy values from the linked {kind === 'user' ? 'user' : kind === 'table' ? 'record' : 'option'} into other columns of this table.
            </p>
          )}
          {rows.map((r, idx) => (
            <div key={idx} className="flex items-center gap-1.5">
              <select value={r.source_column} onChange={(e) => setRow(idx, { source_column: e.target.value })} className={`flex-1 ${selectCls}`}>
                <option value="">— from —</option>
                {sourceOptions.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
              <span className="text-xs text-muted-foreground">→</span>
              <select value={r.target_field_name} onChange={(e) => setRow(idx, { target_field_name: e.target.value })} className={`flex-1 ${selectCls}`}>
                <option value="">— into —</option>
                {targets.map((f) => <option key={f.id} value={f.name}>{f.label || f.name}</option>)}
              </select>
              <button
                type="button"
                onClick={() => onAutoFillChange(rows.filter((_, i) => i !== idx))}
                className="p-1 rounded text-muted-foreground/50 hover:text-destructive"
                title="Remove"
              >
                <Trash2 className="h-3 w-3" />
              </button>
            </div>
          ))}
          <button
            type="button"
            onClick={() => onAutoFillChange([...rows, { source_column: '', target_field_name: '' }])}
            disabled={(kind === 'table' && !link.tableId) || (kind === 'lookup' && !link.lookupId)}
            className="h-7 px-2 rounded border border-border text-[11px] hover:bg-muted/50 flex items-center gap-1 disabled:opacity-50"
          >
            <Plus className="h-3 w-3" /> Add
          </button>
          <p className="text-[11px] text-muted-foreground">
            Filled on every save — forms, grids, API, imports and workflows, in every app using this table — and refreshed when the link changes. A value someone types is never overwritten.
          </p>
        </div>
      )}
    </div>
  )
}
