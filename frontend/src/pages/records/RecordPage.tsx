/**
 * The standard record page — where every drill-down lands.
 *
 *   /orgs/:orgId/apps/:appId/tables/:tableId/records/:recordId
 *   /orgs/:orgId/tables/:tableId/records/:recordId        (org table views)
 *
 * - Header: the record's NAME (the table's title column), not an id, with
 *   breadcrumbs of record names as you drill (Companies › Acme › Ann).
 * - "Linked to" chips for every table link on the record — click to go UP.
 * - Details tab: the record's fields, editable in place. Saving goes through
 *   the normal record API, so defaults, link fills and the app's rules apply.
 * - One tab per child list: every column in the org that links to this
 *   table (no extra setup). The parent column is hidden and locked there;
 *   "New" creates a child already linked to this record; clicking a row
 *   drills DOWN to the child's own record page.
 *
 * Works from any table without a form or data grid configured — those stay
 * available for custom layouts, but nobody has to build one to drill down.
 */
import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ChevronRight, ExternalLink, Link2, Loader2, Plus, Save, Undo2 } from 'lucide-react'
import { tablesApi, type RecordChildLink } from '@/api/tables'
import { Button } from '@/components/ui/button'
import { NavTrail } from '@/components/layout/NavTrail'
import { crumbNavigator, useNavTrail } from '@/components/layout/useNavTrail'
import { RecordActivity } from '@/components/records/RecordActivity'
import { formatFieldValue } from '@/components/records/recordFormat'
import { RelationDisplay } from '@/components/ui/RelationPickerCell'
import { UserDisplay } from '@/components/ui/UserPickerCell'
import { LookupDisplay } from '@/components/ui/LookupCell'
import { FieldInput } from '@/pages/forms/FormEntryPage'
import { FORM_GRID_CLASS, fieldColClass } from '@/components/forms/formLayout'
import { USER_ID_SYSTEM_COLUMNS } from '@/utils/constants'
import { asRenderedField, linkOf } from '@/utils/links'
import { loadRecordLabel, recordPagePath } from '@/utils/recordLabels'
import { cn } from '@/utils/cn'
import type { Field, FormField } from '@/types'

const SYSTEM_COLS = new Set(['id', 'created_at', 'updated_at', 'created_on', 'updated_on', 'created_by', 'updated_by'])

/** A FormField for rendering a table field with the shared FieldInput. */
function asFormField(f: Field): FormField {
  return {
    id: f.id, form_id: '', field_id: f.id, label: f.label || f.name,
    is_required: f.is_required, is_readonly: !!f.is_readonly, display_order: f.display_order,
    col_span: (['textarea', 'rich_text', 'long_text', 'json', 'jsonb'] as string[]).includes(f.field_type) ? 4 : 2,
    step_number: 0, field_type_override: null, visibility_condition: null, validation_rules: null,
    lookup_id: null, relation_display_field: null, lookup_field_map: null, relation_field_map: null,
    relation_table_id: null, created_at: '', updated_at: '',
  } as FormField
}

function toInputValue(v: unknown): string {
  if (v == null) return ''
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

/** Display one stored value the way grids do (names, not ids). */
function CellValue({ field, value, orgId, onOpenLink }: {
  field: Field; value: unknown; orgId: string; onOpenLink?: (tableId: string, id: string) => void
}) {
  if (value == null || value === '') return <span className="text-muted-foreground/40">—</span>
  const link = linkOf(field)
  if (link?.kind === 'table' && link.targetId) {
    return (
      <RelationDisplay
        orgId={orgId} relatedTableId={link.targetId} recordId={String(value)} displayField={link.displayField}
        onOpen={onOpenLink ? () => onOpenLink(link.targetId!, String(value)) : undefined}
      />
    )
  }
  if (link?.kind === 'user' || USER_ID_SYSTEM_COLUMNS.includes(field.name)) {
    return <UserDisplay orgId={orgId} userId={String(value)} />
  }
  if (link?.kind === 'lookup' && link.targetId) return <LookupDisplay value={value} lookupId={link.targetId} />
  return <span className="truncate">{formatFieldValue(value, field)}</span>
}

export function RecordPage() {
  const { orgId, appId, tableId, recordId } = useParams<{ orgId: string; appId?: string; tableId: string; recordId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [tab, setTab] = useState<string>('details')
  const [values, setValues] = useState<Record<string, string>>({})
  const [baseline, setBaseline] = useState<Record<string, string>>({})
  const [saveError, setSaveError] = useState<string | null>(null)

  const { data: table, isLoading: tableLoading } = useQuery({
    queryKey: ['table', tableId],
    queryFn: () => tablesApi.get(orgId!, tableId!),
    enabled: !!tableId,
    staleTime: 60_000,
  })
  const fields = useMemo(() => (table?.fields ?? []).map(asRenderedField), [table])
  const { data: record, isLoading: recordLoading, error: recordError } = useQuery({
    queryKey: ['record', tableId, recordId],
    queryFn: () => tablesApi.getRecord(orgId!, tableId!, recordId!),
    enabled: !!tableId && !!recordId,
    staleTime: 0,
  })
  const { data: title } = useQuery({
    queryKey: ['record-label', tableId, recordId, null],
    queryFn: () => loadRecordLabel(tableId!, recordId!),
    enabled: !!tableId && !!recordId,
    staleTime: 30_000,
  })
  const { data: children = [] } = useQuery({
    queryKey: ['record-children', tableId, recordId],
    queryFn: () => tablesApi.recordChildren(tableId!, recordId!),
    enabled: !!tableId && !!recordId,
  })

  // Reset the editor when the record (or the page) changes.
  useEffect(() => {
    if (!record) return
    const next: Record<string, string> = {}
    for (const f of fields) next[f.id] = toInputValue(record[f.name])
    // eslint-disable-next-line react-hooks/set-state-in-effect -- seed the editor from the loaded record
    setValues(next)
    setBaseline(next)
    setSaveError(null)
  }, [record, fields])
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- a new record starts on Details
    setTab('details')
  }, [recordId])

  const recordName = title ?? (record ? String(record.id ?? '').slice(0, 8) : null)
  const tableName = table?.display_name || table?.name || 'Record'
  const trailScope = appId ? `app:${appId}` : `org:${orgId}`
  const crumbs = useNavTrail(trailScope, recordName ? `${recordName}` : null)

  const editable = fields.filter((f) =>
    !f.is_system && !f.is_primary_key && !SYSTEM_COLS.has(f.name) && f.field_type !== 'formula'
    && !f.restricted_hidden,
  )
  const computed = fields.filter((f) => f.field_type === 'formula' && !f.restricted_hidden)
  const parentLinks = editable
    .map((f) => ({ f, link: linkOf(f) }))
    .filter(({ f, link }) => link?.kind === 'table' && link.targetId && record?.[f.name])
  const dirtyIds = editable.filter((f) => (values[f.id] ?? '') !== (baseline[f.id] ?? '')).map((f) => f.id)

  const openRecord = (tid: string, rid: string) => navigate(recordPagePath(orgId!, appId, tid, rid))

  const save = useMutation({
    mutationFn: () => {
      const byId = new Map(fields.map((f) => [f.id, f]))
      const patch: Record<string, unknown> = {}
      for (const id of dirtyIds) {
        const f = byId.get(id)!
        patch[f.name] = values[id] === '' ? null : values[id]
      }
      return tablesApi.updateRecord(orgId!, tableId!, recordId!, patch)
    },
    onSuccess: () => {
      setSaveError(null)
      qc.invalidateQueries({ queryKey: ['record', tableId, recordId] })
      qc.invalidateQueries({ queryKey: ['record-label', tableId, recordId] })
    },
    onError: (err: { response?: { data?: { error?: { message?: string }; detail?: string } }; message?: string }) => {
      setSaveError(err?.response?.data?.error?.message ?? err?.response?.data?.detail ?? err?.message ?? 'Could not save.')
    },
  })

  if (tableLoading || recordLoading) {
    return <div className="p-8 flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" /> Loading…</div>
  }
  if (recordError || !record || !table) {
    return (
      <div className="p-8 space-y-3">
        <p className="text-sm text-muted-foreground">This record doesn't exist or you don't have access to it.</p>
        <Button variant="outline" size="sm" onClick={() => navigate(-1)}><ArrowLeft className="h-3.5 w-3.5 mr-1" /> Back</Button>
      </div>
    )
  }

  return (
    <div className="p-6 max-w-6xl mx-auto space-y-4">
      <NavTrail crumbs={crumbs} onNavigate={crumbNavigator(navigate)} />

      {/* Header */}
      <div className="flex items-start gap-3">
        <Button variant="ghost" size="sm" onClick={() => navigate(-1)} title="Back" className="mt-0.5">
          <ArrowLeft className="h-4 w-4" />
        </Button>
        <div className="min-w-0 flex-1">
          <p className="text-xs uppercase tracking-wider text-muted-foreground">{tableName}</p>
          <h1 className="text-2xl font-semibold text-foreground truncate">{recordName}</h1>
          {parentLinks.length > 0 && (
            <div className="flex flex-wrap gap-1.5 mt-2">
              {parentLinks.map(({ f, link }) => (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => openRecord(link!.targetId!, String(record[f.name]))}
                  className="flex items-center gap-1.5 text-xs border border-border rounded-full px-2 py-0.5 hover:bg-muted/40"
                  title={`Open the linked ${f.label || f.name}`}
                >
                  <Link2 className="h-3 w-3 text-primary/70" />
                  <span className="text-muted-foreground">{f.label || f.name}:</span>
                  <RelationDisplay orgId={orgId!} relatedTableId={link!.targetId!} recordId={String(record[f.name])} displayField={link!.displayField} />
                </button>
              ))}
            </div>
          )}
        </div>
        {tab === 'details' && dirtyIds.length > 0 && (
          <div className="flex items-center gap-2">
            <Button variant="outline" size="sm" onClick={() => { setValues(baseline); setSaveError(null) }}>
              <Undo2 className="h-3.5 w-3.5 mr-1" /> Discard
            </Button>
            <Button size="sm" onClick={() => save.mutate()} disabled={save.isPending}>
              {save.isPending ? <Loader2 className="h-3.5 w-3.5 mr-1 animate-spin" /> : <Save className="h-3.5 w-3.5 mr-1" />}
              Save {dirtyIds.length > 1 ? `${dirtyIds.length} changes` : 'change'}
            </Button>
          </div>
        )}
      </div>

      {/* Tabs: Details, one per child list, Activity */}
      <div className="flex items-center gap-1 border-b border-border overflow-x-auto">
        {[
          { key: 'details', label: 'Details' },
          ...children.map((c) => ({
            key: `child:${c.field_id}`,
            label: children.filter((x) => x.table_id === c.table_id).length > 1 ? `${c.display_name} (${c.label})` : c.display_name,
            count: c.count,
          })),
          { key: 'activity', label: 'Activity' },
        ].map((t) => (
          <button
            key={t.key}
            type="button"
            onClick={() => setTab(t.key)}
            className={cn(
              'px-3 py-2 text-sm border-b-2 -mb-px whitespace-nowrap transition-colors',
              tab === t.key ? 'border-primary text-foreground font-medium' : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            {t.label}
            {'count' in t && <span className="ml-1.5 text-[11px] rounded-full bg-muted px-1.5 py-0.5 text-muted-foreground">{t.count}</span>}
          </button>
        ))}
      </div>

      {tab === 'details' && (
        <div className="space-y-4">
          {saveError && <p className="text-sm text-destructive">{saveError}</p>}
          <div className={FORM_GRID_CLASS}>
            {editable.map((f) => (
              <div key={f.id} className={cn(fieldColClass(asFormField(f).col_span, f.field_type), dirtyIds.includes(f.id) && 'rounded-md ring-1 ring-warning/40 p-1 -m-1')}>
                {f.is_readonly || f.restricted_readonly || f.field_type === 'sequence' ? (
                  <div>
                    <label className="block text-sm font-medium text-foreground mb-1.5">{f.label || f.name}</label>
                    <div className="min-h-[36px] flex items-center text-sm">
                      <CellValue field={f} value={record[f.name]} orgId={orgId!} onOpenLink={openRecord} />
                    </div>
                  </div>
                ) : (
                  <FieldInput
                    ff={asFormField(f)}
                    tableField={f}
                    value={values[f.id] ?? ''}
                    onChange={(v) => setValues((prev) => ({ ...prev, [f.id]: v }))}
                    orgId={orgId}
                    fieldIdByName={(n) => fields.find((x) => x.name === n)?.id}
                    onApplyMap={(patch) => setValues((prev) => ({ ...prev, ...patch }))}
                  />
                )}
              </div>
            ))}
            {computed.map((f) => (
              <div key={f.id} className={fieldColClass(2, f.field_type)}>
                <label className="block text-sm font-medium text-foreground mb-1.5">{f.label || f.name}</label>
                <div className="min-h-[36px] flex items-center text-sm text-muted-foreground">
                  <CellValue field={f} value={record[f.name]} orgId={orgId!} />
                </div>
              </div>
            ))}
          </div>
          <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs text-muted-foreground border-t border-border pt-3">
            {record.created_by ? <span className="flex items-center gap-1">Created by <UserDisplay orgId={orgId!} userId={String(record.created_by)} /></span> : null}
            {record.created_on || record.created_at ? <span>on {new Date(String(record.created_on ?? record.created_at)).toLocaleString()}</span> : null}
            {record.updated_on ? <span>· updated {new Date(String(record.updated_on)).toLocaleString()}</span> : null}
          </div>
        </div>
      )}

      {children.map((c) =>
        tab === `child:${c.field_id}` ? (
          <ChildRecordList
            key={c.field_id}
            orgId={orgId!}
            link={c}
            parentId={recordId!}
            parentName={recordName ?? ''}
            onOpen={(rid) => openRecord(c.table_id, rid)}
          />
        ) : null,
      )}

      {tab === 'activity' && (
        <RecordActivity orgId={orgId!} tableId={tableId!} recordId={recordId!} fields={fields} />
      )}
    </div>
  )
}

/** One child list on a record page: rows of `link.table_id` whose
 *  `link.fk_column` points at the parent. The parent column itself is hidden
 *  (every row has the same value) and locked — "New" creates a row already
 *  linked to the parent. Clicking a row drills down to its record page. */
function ChildRecordList({ orgId, link, parentId, parentName, onOpen }: {
  orgId: string; link: RecordChildLink; parentId: string; parentName: string
  onOpen: (recordId: string) => void
}) {
  const qc = useQueryClient()
  const [page, setPage] = useState(1)
  const [error, setError] = useState<string | null>(null)
  const { data: childTable } = useQuery({
    queryKey: ['table', link.table_id],
    queryFn: () => tablesApi.get(orgId, link.table_id),
    staleTime: 60_000,
  })
  const { data: rows, isLoading } = useQuery({
    queryKey: ['child-records', link.table_id, link.fk_column, parentId, page],
    queryFn: () => tablesApi.listRecords(orgId, link.table_id, {
      filter_col: link.fk_column, filter_val: parentId, page, page_size: 50,
    }),
  })
  const columns = (childTable?.fields ?? [])
    .map(asRenderedField)
    .filter((f) => !f.is_system && !f.is_primary_key && !SYSTEM_COLS.has(f.name)
      && f.name !== link.fk_column && !f.restricted_hidden)
    .slice(0, 8)

  const create = useMutation({
    mutationFn: () => tablesApi.createRecord(orgId, link.table_id, { [link.fk_column]: parentId }),
    onSuccess: (rec) => {
      qc.invalidateQueries({ queryKey: ['record-children'] })
      qc.invalidateQueries({ queryKey: ['child-records', link.table_id] })
      onOpen(String(rec.id))
    },
    onError: (err: { response?: { data?: { error?: { message?: string } } }; message?: string }) =>
      setError(err?.response?.data?.error?.message ?? err?.message ?? 'Could not create.'),
  })

  const items = rows?.items ?? []
  const total = rows?.total ?? items.length
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <p className="text-sm text-muted-foreground flex-1">
          {link.display_name} linked to <span className="text-foreground font-medium">{parentName}</span>
          {link.label && link.label.toLowerCase() !== link.fk_column ? <> via {link.label}</> : null}
        </p>
        <Button size="sm" variant="outline" onClick={() => create.mutate()} disabled={create.isPending}>
          {create.isPending ? <Loader2 className="h-3.5 w-3.5 mr-1 animate-spin" /> : <Plus className="h-3.5 w-3.5 mr-1" />}
          New
        </Button>
      </div>
      {error && <p className="text-sm text-destructive">{error}</p>}
      <div className="rounded-md border border-border overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-muted/30 text-left">
              <th className="w-8" />
              {columns.map((f) => (
                <th key={f.id} className="px-3 py-2 text-xs font-medium text-muted-foreground whitespace-nowrap">{f.label || f.name}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {isLoading && (
              <tr><td colSpan={columns.length + 1} className="px-3 py-6 text-center text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin inline" /></td></tr>
            )}
            {!isLoading && items.length === 0 && (
              <tr><td colSpan={columns.length + 1} className="px-3 py-6 text-center text-muted-foreground text-sm">Nothing linked yet.</td></tr>
            )}
            {items.map((r) => (
              <tr
                key={String(r.id)}
                onClick={() => onOpen(String(r.id))}
                className="border-t border-border hover:bg-muted/30 cursor-pointer"
              >
                <td className="pl-2 text-muted-foreground/60"><ExternalLink className="h-3.5 w-3.5" /></td>
                {columns.map((f) => (
                  <td key={f.id} className="px-3 py-2 max-w-[240px]">
                    <CellValue field={f} value={r[f.name]} orgId={orgId} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {total > 50 && (
        <div className="flex items-center justify-end gap-2 text-xs text-muted-foreground">
          <span>{(page - 1) * 50 + 1}–{Math.min(page * 50, total)} of {total}</span>
          <Button size="sm" variant="outline" disabled={page === 1} onClick={() => setPage((p) => p - 1)}>Prev</Button>
          <Button size="sm" variant="outline" disabled={page * 50 >= total} onClick={() => setPage((p) => p + 1)}>
            Next <ChevronRight className="h-3 w-3 ml-1" />
          </Button>
        </div>
      )}
    </div>
  )
}
