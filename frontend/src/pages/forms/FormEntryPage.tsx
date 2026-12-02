import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { ArrowLeft, CheckCircle2, Plus, Trash2, Table2, Layers, Paperclip, Upload, Pencil, X, Eye, Mic } from 'lucide-react'
import { useState, useEffect, useRef, useCallback, type ReactNode } from 'react'
import { formsApi } from '@/api/forms'
import { membersApi } from '@/api/members'
import { tablesApi } from '@/api/tables'
import { lookupsApi } from '@/api/lookups'
import { savedViewsApi } from '@/api/savedViews'
import { rulesApi, evaluateVisibilityPredicate, evaluateConditionTree, type VisibilityPredicate, type ConditionTree } from '@/api/rules'
import { LookupDisplay, LookupPickerSelect } from '@/components/ui/LookupCell'
import { RecordSwitcher } from '@/components/forms/RecordSwitcher'
import {
  FORM_GRID_CLASS, fieldColClass, DIRTY_FIELD_CLASS, useUnsavedGuard,
  useFieldAnchors, submitHotkeyHandler,
} from '@/components/forms/formLayout'
import { ErrorSummaryChip, RequiredCounter } from '@/components/forms/FormStatusChips'
import { ChildGridSection } from '@/components/forms/ChildGridSection'
import { useStagedChildren, partialChildFailureMessage, type ChildCommitPlan } from '@/components/forms/stagedChildren'
import { toast } from '@/components/ui/toaster'
import { Button } from '@/components/ui/button'
import { Input, Textarea } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { RelationPickerCell, RelationDisplay } from '@/components/ui/RelationPickerCell'
import { UserPickerCell, UserDisplay } from '@/components/ui/UserPickerCell'
import { FilePreviewModal, ImageMarkupEditor, SvgCell } from '@/components/tables/FileAttachmentTools'
import { isImageSrc, embedFilename, extractFilename, getDisplayableSrc, FILE_SIZE_LIMIT_BYTES, FILE_SIZE_LIMIT_LABEL, isBlobRef } from '@/components/tables/fileAttachmentUtils'
import { AttachmentAppProvider, useAttachmentAppId } from '@/components/tables/AttachmentContext'
import { AttachmentImage } from '@/components/tables/AttachmentImage'
import { uploadAttachment } from '@/components/tables/useFileUpload'
import type { FormField, Field, FormTab, VisibilityCondition, TableRelationship } from '@/types'
import type { DataGridAttachment, Form } from '@/types/form'
import { designerApi } from '@/api/designer'
import type { ChildSection } from './FormBuilderPage'
import { computeCreateDefaults, userAutoFillPatch } from '@/utils/formDefaults'
import { formFieldView, linkFillPatch, linkOf, renderedTable } from '@/utils/links'
import { formatCurrency, formatNumber, formatPercent, formatDate, formatDateTime } from '@/utils/formatters'
import { USER_ID_SYSTEM_COLUMNS } from '@/utils/constants'
import { cn } from '@/utils/cn'
import { isIdColumn, titleColumn } from '@/utils/recordLabels'
import { fieldLabel, relatedLayout } from '@/utils/formLayout'

/** Apply the formula field's `result_format` to a computed value. NULL or
 *  unknown formats fall back to the raw string. */
function formatFormulaValue(value: unknown, format?: string | null): string {
  if (value == null || value === '') return ''
  switch (format) {
    case 'currency': return formatCurrency(value)
    case 'percent':  return formatPercent(value)
    case 'number':   return formatNumber(value)
    case 'date':     return formatDate(String(value))
    case 'datetime': return formatDateTime(String(value))
    default:         return String(value)
  }
}
import { useAuthStore } from '@/store/authStore'
import { useVoiceFormFill, FILLABLE_VOICE_TYPES } from '@/hooks/useVoiceFormFill'
import type { VoiceFieldMeta } from '@/api/ai'

// ── Visibility evaluation ────────────────────────────────────────────────────

/** Shape of a single bound visibility entry — comes from
 *  `getFormVisibilityRules`. Either / both of predicate_json (legacy single
 *  clause) and condition_json (modern tree) may be set; targets_json lists
 *  extra field ids the show/hide applies to (besides the bound field). */
type VisibilityRuleEntry = {
  predicate_json: VisibilityPredicate | null
  condition_json: ConditionTree | null
  targets_json: string[] | null
}

/** Field is visible when the inline condition (if any) AND every bound
 *  visibility rule (own + targeted from elsewhere) all pass.
 *
 *  Rule resolution per bound field:
 *    - if condition_json is set, evaluate the tree (preferred path)
 *    - else if predicate_json is set, evaluate the single clause
 *    - else: no-op (true)
 *
 *  Multi-target: a rule attached to field A with targets [B, C] hides
 *  A, B, and C when its condition is false. So evaluating "is B visible"
 *  must check rules bound to *any* form field whose targets include B. */
function isVisible(
  ff: FormField,
  values: Record<string, string>,
  ruleVisibilityByFf: Record<string, VisibilityRuleEntry[]> = {},
  formFieldToTableFieldId: Record<string, string> = {},
  currentRoleId?: string | null,
): boolean {
  const augmented = currentRoleId
    ? { ...values, __current_role_id__: currentRoleId }
    : values

  const cond = ff.visibility_condition
  if (cond && cond.field_id && !evaluateVisibilityPredicate(cond, augmented)) return false

  const tableFieldId = formFieldToTableFieldId[ff.id]
  const evalEntry = (e: VisibilityRuleEntry): boolean => {
    if (e.condition_json) return evaluateConditionTree(e.condition_json, augmented)
    if (e.predicate_json) return evaluateVisibilityPredicate(e.predicate_json, augmented)
    return true
  }

  // Direct rules bound to this form field.
  for (const e of ruleVisibilityByFf[ff.id] ?? []) {
    if (!evalEntry(e)) return false
  }
  // Multi-target — rules bound to other fields that target this one.
  if (tableFieldId) {
    for (const [otherFfId, entries] of Object.entries(ruleVisibilityByFf)) {
      if (otherFfId === ff.id) continue
      for (const e of entries) {
        if (!(e.targets_json && e.targets_json.includes(tableFieldId))) continue
        if (!evalEntry(e)) return false
      }
    }
  }
  return true
}

// ── Validation ───────────────────────────────────────────────────────────────

/**
 * Frontend pre-flight validation. Only checks `is_required` (a Field-level flag).
 * All other validation rules now live in `table_validation_rules` and are
 * enforced server-side by ValidationService — errors come back from the
 * submit response and are surfaced via `submitMutation.error`.
 */
function validateField(ff: FormField, value: string, tableField?: Field): string | null {
  const required = ff.is_required || tableField?.is_required
  if (required && !value.trim()) return 'This field is required'
  return null
}

// ── Lookup field input (separate component to use hooks) ──────────────────────

/** A link's field-level fill preview, keyed by target field id (form state). */
function fieldFillById(
  tableField: Field | undefined,
  picked: Parameters<typeof linkFillPatch>[1],
  fieldIdByName?: (columnName: string) => string | undefined,
): Record<string, string> {
  if (!fieldIdByName) return {}
  const out: Record<string, string> = {}
  for (const [col, v] of Object.entries(linkFillPatch(tableField, picked))) {
    const id = fieldIdByName(col)
    if (id) out[id] = v
  }
  return out
}

function LookupFieldInput({
  ff, tableField, lookupId, value, onChange, error, onApplyMap, fieldIdByName,
}: {
  ff: FormField
  tableField: Field | undefined
  lookupId: string
  value: string
  onChange: (v: string) => void
  error?: string | null
  /** Apply the field's lookup→field map on pick: a patch keyed by target
   *  field_id that the parent merges into the form values. */
  onApplyMap?: (patch: Record<string, string>) => void
  fieldIdByName?: (columnName: string) => string | undefined
}) {
  const { data: options = [] } = useQuery({
    queryKey: ['lookup-options', lookupId],
    queryFn: () => lookupsApi.resolve(lookupId),
    staleTime: 60_000,
    enabled: !!lookupId,
  })
  const label = fieldLabel(ff, tableField)
  const required = ff.is_required || tableField?.is_required

  // On pick, copy each mapped lookup column into its target form field.
  const handlePick = (v: string) => {
    onChange(v)
    if (!onApplyMap) return
    const opt = options.find((o) => o.value === v)
    // Field-level fills (server-enforced) first, then a legacy per-form map.
    const patch: Record<string, string> = fieldFillById(tableField, opt ?? null, fieldIdByName)
    const map = ff.lookup_field_map ?? []
    if (!opt) {
      if (Object.keys(patch).length) onApplyMap(patch)
      return
    }
    for (const m of map) {
      if (!m.source || !m.target || m.hidden) continue
      const src = m.source === 'value' ? opt.value
        : m.source === 'label' ? opt.label
        : opt.extras?.[m.source]
      patch[m.target] = src == null ? '' : String(src)
    }
    if (Object.keys(patch).length) onApplyMap(patch)
  }

  return (
    <div>
      <label className="block text-sm font-medium text-foreground mb-1.5">
        <span className="flex items-center gap-1.5 flex-wrap">
          {label}
          {required && <span className="text-destructive">*</span>}
        </span>
      </label>
      <select
        value={value}
        onChange={(e) => handlePick(e.target.value)}
        required={required}
        className="w-full h-9 px-3 rounded-md border border-border bg-surface text-sm text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
      >
        <option value="">— select —</option>
        {options.map((o) => (
          <option key={o.value} value={o.value}>{o.label}</option>
        ))}
      </select>
      {error && <p className="text-xs text-destructive mt-1">{error}</p>}
    </div>
  )
}

// ── Field input renderer ─────────────────────────────────────────────────────

export function FieldInput({
  ff, tableField, value, onChange, error, formulaValue, orgId, onApplyMap, fieldIdByName,
}: {
  ff: FormField
  tableField: Field | undefined
  value: string
  onChange: (v: string) => void
  error?: string | null
  formulaValue?: unknown
  orgId?: string
  /** When this field is a lookup with a lookup_field_map, fired on pick with a
   *  patch keyed by target field_id so the parent can auto-fill other fields. */
  onApplyMap?: (patch: Record<string, string>) => void
  /** Column name → table field id, so a picked user's name/email can be
   *  live-filled into the columns the field's auto_populate names. */
  fieldIdByName?: (columnName: string) => string | undefined
}) {
  const view = formFieldView(ff, tableField)
  const effectiveType = view.type
  const label = fieldLabel(ff, tableField)
  const required = ff.is_required || tableField?.is_required
  const unique = tableField?.is_unique

  const labelEl = (
    <label className="block text-sm font-medium text-foreground mb-1.5">
      <span className="flex items-center gap-1.5 flex-wrap">
        {label}
        {required && <span className="text-destructive">*</span>}
        {unique && <span className="text-[10px] font-normal text-muted-foreground border border-border rounded px-1 py-px">unique</span>}
      </span>
    </label>
  )

  if (effectiveType === 'formula') {
    const hasValue = formulaValue != null && formulaValue !== ''
    return (
      <div>
        {labelEl}
        <div className="flex items-center gap-2 h-9 px-3 rounded-md border border-border bg-muted/40 text-sm">
          <span className="font-semibold text-primary/60 shrink-0">ƒ</span>
          {hasValue
            ? <span className="text-foreground">{formatFormulaValue(formulaValue, tableField?.result_format)}</span>
            : <span className="italic text-xs text-muted-foreground">Computed automatically</span>
          }
        </div>
      </div>
    )
  }

  // Read-only fields render as a value chip — covers (a) admin-flagged
  // `is_readonly`, (b) `sequence` fields (auto-numbered server-side so the
  // user shouldn't be able to type into them, even if the readonly flag
  // wasn't set on legacy fields), and (c) system columns like created_at,
  // updated_at, created_by, updated_by which the DB layer maintains.
  if (view.readonly) {
    const empty = value == null || value === ''
    const roLink = view.overridden ? null : linkOf(tableField)
    let content: ReactNode
    if (empty) {
      content = <span className="italic text-xs text-muted-foreground">Read-only — set automatically</span>
    } else if (roLink?.kind === 'table' && roLink.targetId && orgId) {
      content = <RelationDisplay orgId={orgId} relatedTableId={roLink.targetId} recordId={value} displayField={ff.relation_display_field ?? roLink.displayField} />
    } else if (roLink?.kind === 'lookup' && roLink.targetId) {
      content = <LookupDisplay value={value} lookupId={roLink.targetId} />
    } else if ((effectiveType === 'user' || USER_ID_SYSTEM_COLUMNS.includes(tableField?.name ?? '')) && orgId) {
      // created_by/updated_by are plain `text` columns holding a user id —
      // still render the member (UserDisplay), not the raw id.
      content = <UserDisplay orgId={orgId} userId={value} />
    } else if (effectiveType === 'datetime') {
      content = <span className="truncate">{formatDateTime(value)}</span>
    } else if (effectiveType === 'date') {
      content = <span className="truncate">{formatDate(value)}</span>
    } else {
      content = <span className="truncate">{value}</span>
    }
    return (
      <div>
        {labelEl}
        <div className="flex items-center min-h-9 px-3 rounded-md border border-border bg-muted/30 text-sm text-foreground">
          {content}
        </div>
      </div>
    )
  }

  if (effectiveType === 'boolean') {
    return (
      <div className="flex items-center gap-3">
        <input id={ff.id} type="checkbox" checked={value === 'true'} onChange={(e) => onChange(e.target.checked ? 'true' : 'false')} className="h-4 w-4 rounded border-border" />
        <label htmlFor={ff.id} className="text-sm font-medium text-foreground cursor-pointer">{label}</label>
        {error && <p className="text-xs text-destructive mt-1">{error}</p>}
      </div>
    )
  }

  if (effectiveType === 'rich_text' || effectiveType === 'textarea') {
    return (
      <div>
        {labelEl}
        <Textarea value={value} onChange={(e) => onChange(e.target.value)} required={required} rows={4} placeholder={`Enter ${label.toLowerCase()}…`} />
        {error && <p className="text-xs text-destructive mt-1">{error}</p>}
      </div>
    )
  }

  if (effectiveType === 'lookup') {
    // Prefer the per-form-field override lookup_id (set via the Form
    // Builder when the user overrode a non-lookup field to lookup type);
    // fall back to the underlying table field's native lookup id stored
    // in `formula`.
    const lookupId = ff.lookup_id ?? tableField?.formula
    if (lookupId) {
      return (
        <LookupFieldInput
          ff={ff}
          tableField={tableField}
          lookupId={lookupId}
          value={value}
          onChange={onChange}
          error={error}
          onApplyMap={onApplyMap}
          fieldIdByName={fieldIdByName}
        />
      )
    }
  }

  // A foreign-key field (one carrying related_table_id) renders as a Table
  // Link record-picker by DEFAULT — showing a raw record id is never useful.
  // An explicit render override still wins; auto-relation only applies when
  // the form field has no override of its own.
  // The table this Table-Link points to: a real FK column's related_table_id,
  // else the table picked in the form builder (relation_table_id) when the
  // column was overridden to "Relation (Table Link)".
  const relRelatedTableId = tableField?.related_table_id ?? ff.relation_table_id
  if (relRelatedTableId && orgId && (effectiveType === 'relation' || !view.overridden)) {
    return (
      <div>
        {labelEl}
        <div className="flex items-center gap-2 min-h-[36px] rounded-md border border-border bg-surface px-1">
          {value ? (
            <div className="flex-1 min-w-0">
              <RelationDisplay orgId={orgId} relatedTableId={relRelatedTableId} recordId={value} displayField={ff.relation_display_field ?? linkOf(tableField)?.displayField} />
            </div>
          ) : null}
          <div className={value ? 'border-t-0' : 'w-full'}>
            <RelationPickerCell
              orgId={orgId}
              relatedTableId={relRelatedTableId}
              value={value}
              onCommit={(v) => {
                onChange(v)
                // Clearing the link clears what it filled (preview of the server).
                if (!v && onApplyMap) {
                  const patch = fieldFillById(tableField, null, fieldIdByName)
                  if (Object.keys(patch).length) onApplyMap(patch)
                }
              }}
              displayField={ff.relation_display_field ?? linkOf(tableField)?.displayField}
              onPickRecord={(rec) => {
                // "Join" pull-through: the field's own fills (server-enforced),
                // then a legacy per-form map, keyed by target field_id.
                if (!onApplyMap) return
                const patch: Record<string, string> = fieldFillById(tableField, rec, fieldIdByName)
                const map = ff.relation_field_map ?? []
                for (const m of map) {
                  if (!m.source || !m.target || m.hidden) continue
                  const v = rec[m.source]
                  patch[m.target] = v == null ? '' : String(v)
                }
                if (Object.keys(patch).length) onApplyMap(patch)
              }}
            />
          </div>
        </div>
        {error && <p className="text-xs text-destructive mt-1">{error}</p>}
      </div>
    )
  }

  if (effectiveType === 'user' && orgId) {
    return (
      <div>
        {labelEl}
        <div className="flex items-center gap-2 min-h-[36px] rounded-md border border-border bg-surface px-1">
          {value ? (
            <div className="flex-1 min-w-0">
              <UserDisplay orgId={orgId} userId={value} />
            </div>
          ) : null}
          <div className={value ? '' : 'w-full'}>
            <UserPickerCell
              orgId={orgId}
              value={value}
              onCommit={(userId, member) => {
                onChange(userId)
                // Preview the server's user auto-fill (name / email columns).
                if (!onApplyMap || !fieldIdByName || (userId && !member)) return
                const byName = userAutoFillPatch(tableField, member ?? null)
                const patch: Record<string, string> = {}
                for (const [col, v] of Object.entries(byName)) {
                  const id = fieldIdByName(col)
                  if (id) patch[id] = v
                }
                if (Object.keys(patch).length) onApplyMap(patch)
              }}
            />
          </div>
        </div>
        {error && <p className="text-xs text-destructive mt-1">{error}</p>}
      </div>
    )
  }

  if (effectiveType === 'file') {
    return (
      <div>
        {labelEl}
        <FileFieldInput value={value} onChange={onChange} storageMode={tableField?.attachment_storage} />
        {error && <p className="text-xs text-destructive mt-1">{error}</p>}
      </div>
    )
  }

  if (effectiveType === 'svg') {
    return (
      <div>
        {labelEl}
        <div className="rounded-md border border-border bg-surface/50 px-3 py-2">
          <SvgCell value={value} onSave={onChange} variant="block" storageMode={tableField?.attachment_storage} />
        </div>
        {error && <p className="text-xs text-destructive mt-1">{error}</p>}
      </div>
    )
  }

  const inputType: Record<string, string> = { number: 'number', currency: 'number', date: 'date', datetime: 'datetime-local', email: 'email', url: 'url', phone: 'tel' }

  return (
    <div>
      {labelEl}
      <Input
        type={inputType[effectiveType] ?? 'text'}
        step={effectiveType === 'currency' ? '0.01' : undefined}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        required={required}
        placeholder={effectiveType === 'currency' ? '0.00' : `Enter ${label.toLowerCase()}…`}
        className={error ? 'border-destructive focus:ring-destructive' : ''}
      />
      {error && <p className="text-xs text-destructive mt-1">{error}</p>}
    </div>
  )
}

// ── File / image attachment field ─────────────────────────────────────────────

/**
 * Upload + preview + replace + (for images) markup-edit. Mirrors the table's
 * FileCell and the drawer's FileValue so users see the same affordances in
 * forms (including the published portal's FormPopupModal).
 */
function FileFieldInput({ value, onChange, storageMode }: { value: string; onChange: (v: string) => void; storageMode?: 'blob' | 'embedded' | null }) {
  const appId = useAttachmentAppId()
  const useBlob = storageMode === 'blob' && !!appId
  const inputRef = useRef<HTMLInputElement>(null)
  const [previewOpen, setPreviewOpen] = useState(false)
  const [editOpen, setEditOpen] = useState(false)
  const [busy, setBusy] = useState(false)

  const str = value ?? ''
  const isDataUri = str.startsWith('data:')
  const isUrl = str.startsWith('http://') || str.startsWith('https://')
  const isViewable = isDataUri || isUrl || isBlobRef(str)
  const name = extractFilename(str, '')
  const isImage = isImageSrc(str)

  async function handleFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setBusy(true)
    try {
      onChange(await uploadAttachment(file, 'file', { appId, useBlob }))
    } catch (err) {
      alert((err as Error).message || 'Upload failed.')
    } finally {
      setBusy(false)
    }
  }

  if (!str) {
    return (
      <div>
        <button
          type="button"
          onClick={() => inputRef.current?.click()}
          className="inline-flex items-center gap-1.5 rounded-md border border-dashed border-border bg-surface px-3 py-2 text-sm text-muted-foreground hover:border-primary/50 hover:text-primary transition-colors"
        >
          <Upload className="h-3.5 w-3.5" /> Choose file
        </button>
        <input ref={inputRef} type="file" className="sr-only" onChange={handleFile} />
      </div>
    )
  }

  return (
    <div className="flex items-start gap-3 rounded-md border border-border bg-surface p-2.5">
      {isImage && isViewable ? (
        <button
          type="button"
          onClick={() => setPreviewOpen(true)}
          className="h-16 w-16 shrink-0 rounded border border-border overflow-hidden hover:ring-1 hover:ring-primary"
          title="Click to preview"
        >
          <AttachmentImage appId={appId} value={str} alt={name} className="h-full w-full object-cover" />
        </button>
      ) : (
        <div className="h-16 w-16 shrink-0 rounded border border-border bg-muted/30 flex items-center justify-center">
          <Paperclip className="h-5 w-5 text-muted-foreground" />
        </div>
      )}
      <div className="flex-1 min-w-0">
        {isViewable ? (
          <button
            type="button"
            onClick={() => setPreviewOpen(true)}
            className="text-sm text-primary hover:underline truncate block text-left max-w-full"
            title={name}
          >
            {name || 'file'}
          </button>
        ) : (
          <span className="text-sm text-foreground truncate block">{name || 'file'}</span>
        )}
        <div className="flex items-center gap-2 mt-1.5 flex-wrap">
          {isViewable && (
            <button
              type="button"
              onClick={() => setPreviewOpen(true)}
              className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
            >
              <Eye className="h-3 w-3" /> View
            </button>
          )}
          {isImage && isViewable && !isBlobRef(str) && (
            <button
              type="button"
              onClick={() => setEditOpen(true)}
              className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-primary"
            >
              <Pencil className="h-3 w-3" /> Edit
            </button>
          )}
          <button
            type="button"
            onClick={() => inputRef.current?.click()}
            disabled={busy}
            className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-primary disabled:opacity-40"
          >
            <Upload className="h-3 w-3" /> Replace
          </button>
          <button
            type="button"
            onClick={() => onChange('')}
            className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-destructive"
          >
            <X className="h-3 w-3" /> Remove
          </button>
          <input ref={inputRef} type="file" className="sr-only" onChange={handleFile} />
        </div>
      </div>
      {previewOpen && (
        <FilePreviewModal open={previewOpen} src={str} fileName={name || 'file'} appId={appId} onClose={() => setPreviewOpen(false)} />
      )}
      {editOpen && (
        <ImageMarkupEditor
          open={editOpen}
          src={str}
          fileName={name || 'image.png'}
          onSave={(v) => { onChange(v); setEditOpen(false) }}
          onClose={() => setEditOpen(false)}
        />
      )}
    </div>
  )
}

// ── Child record section ─────────────────────────────────────────────────────

function ChildRecordSection({
  orgId,
  section,
  rows,
  onRowsChange,
}: {
  orgId: string
  section: ChildSection
  rows: Record<string, string>[]
  onRowsChange: (rows: Record<string, string>[]) => void
}) {
  const { data: childTable } = useQuery({
    queryKey: ['table', section.child_table_id],
    queryFn: () => tablesApi.get(orgId, section.child_table_id),
    staleTime: 60_000,
    enabled: !!section.child_table_id,
  })

  // Child-section columns are now driven entirely by the child table's
  // default saved view (hidden_cols + col_order). Section-level overrides
  // (`section.columns` / `section.column_labels`) are no longer used —
  // edit the table's default view to change which columns appear, in what
  // order, and what labels (via the field's `label`).
  const { data: savedViews = [] } = useQuery({
    queryKey: ['saved-views', section.child_table_id],
    queryFn: () => savedViewsApi.list(section.child_table_id),
    staleTime: 60_000,
    enabled: !!section.child_table_id,
  })
  const defaultView = savedViews.find((v) => v.is_default) ?? null

  const allCols = (childTable?.fields ?? []).filter(
    (f) => !f.is_primary_key && f.name !== section.fk_column &&
      !['created_at', 'updated_at', 'created_by', 'updated_by'].includes(f.name),
  )
  const hiddenColNames = new Set(defaultView?.config.hidden_cols ?? [])
  const visibleCols = allCols.filter((f) => !hiddenColNames.has(f.name))
  // Apply col_order from the default view; any field not in col_order falls
  // through to its natural display_order position (already sorted by allCols
  // since table.fields comes ordered by display_order from the API).
  const colOrder = defaultView?.config.col_order ?? []
  const columns = colOrder.length === 0
    ? visibleCols
    : (() => {
        const byId = new Map(visibleCols.map((f) => [f.id, f]))
        const seen = new Set<string>()
        const out: Field[] = []
        for (const id of colOrder) {
          const f = byId.get(id)
          if (f) { out.push(f); seen.add(id) }
        }
        for (const f of visibleCols) {
          if (!seen.has(f.id)) out.push(f)
        }
        return out
      })()

  const addRow = () => {
    onRowsChange([...rows, Object.fromEntries(columns.map((f) => [f.name, '']))])
  }

  const updateCell = (rowIdx: number, col: string, val: string) => {
    onRowsChange(rows.map((r, i) => i === rowIdx ? { ...r, [col]: val } : r))
  }

  /** Patch multiple cells in a single row atomically. Used by live
   *  auto-populate so the lookup pick AND the denormalised target columns
   *  apply in one state update — avoids the lookup-value-only render
   *  flickering before targets land. */
  const updateRowCells = (rowIdx: number, patch: Record<string, string>) => {
    onRowsChange(rows.map((r, i) => i === rowIdx ? { ...r, ...patch } : r))
  }

  const removeRow = (rowIdx: number) => {
    onRowsChange(rows.filter((_, i) => i !== rowIdx))
  }

  if (columns.length === 0 && !childTable) return null

  return (
    <div className="rounded-lg border border-info/20 bg-card overflow-hidden">
      <div className="flex items-center gap-2 px-4 py-2.5 border-b border-border bg-surface">
        <Table2 className="h-3.5 w-3.5 text-info shrink-0" />
        <span className="text-sm font-medium text-foreground">{section.label || section.child_table_name}</span>
        <Badge variant="outline" className="text-[10px] ml-auto">{rows.length} row{rows.length !== 1 ? 's' : ''}</Badge>
      </div>

      <div className="p-4">
        {columns.length === 0 ? (
          <p className="text-xs text-muted-foreground text-center py-4">Loading columns…</p>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full text-xs border-collapse">
                <thead>
                  <tr className="border-b border-border">
                    {columns.map((f) => (
                      <th key={f.name} className="text-left text-xs font-medium text-muted-foreground px-2 py-1.5 whitespace-nowrap">
                        {f.label || f.name.replace(/_/g, ' ')}
                        {f.is_required && <span className="text-destructive ml-0.5">*</span>}
                      </th>
                    ))}
                    <th className="w-8" />
                  </tr>
                </thead>
                <tbody>
                  {rows.length === 0 ? (
                    <tr>
                      <td colSpan={columns.length + 1} className="px-2 py-4 text-center text-xs text-muted-foreground">
                        No rows yet. Click "Add Row" to add child records.
                      </td>
                    </tr>
                  ) : (
                    rows.map((row, rowIdx) => (
                      <tr key={rowIdx} className={rowIdx % 2 === 0 ? 'bg-surface/50' : ''}>
                        {columns.map((f) => {
                          const inputType: Record<string, string> = { number: 'number', currency: 'number', date: 'date', datetime: 'datetime-local', email: 'email' }
                          const cellReadOnly = f.is_readonly || f.field_type === 'formula' || f.field_type === 'sequence'
                          const isCurrency = f.field_type === 'currency'
                          return (
                            <td key={f.name} className="px-1 py-1">
                              {cellReadOnly ? (
                                <div className="h-7 w-full min-w-[80px] flex items-center px-2 text-xs text-foreground bg-muted/30 border border-dashed border-border rounded">
                                  {row[f.name] != null && row[f.name] !== ''
                                    ? <span className="truncate">{formatFormulaValue(row[f.name], f.field_type === 'formula' ? f.result_format : f.field_type)}</span>
                                    : <span className="italic text-muted-foreground/60">—</span>}
                                </div>
                              ) : f.field_type === 'boolean' ? (
                                <input
                                  type="checkbox"
                                  checked={row[f.name] === 'true'}
                                  onChange={(e) => updateCell(rowIdx, f.name, e.target.checked ? 'true' : 'false')}
                                  className="h-4 w-4 rounded ml-1"
                                />
                              ) : f.field_type === 'lookup' && f.formula ? (
                                <LookupPickerSelect
                                  lookupId={f.formula}
                                  value={row[f.name] ?? ''}
                                  onChange={(v) => updateCell(rowIdx, f.name, v)}
                                  onPickedOption={(opt) => {
                                    // Live auto-populate: copy the picked
                                    // lookup row's columns into the sibling
                                    // cells configured on this field. The
                                    // pick is treated as the source of truth
                                    // — switching to a new lookup option
                                    // refreshes every configured target so
                                    // the row stays consistent with the
                                    // chosen lookup row (mirrors backend
                                    // snapshot-at-pick semantics).
                                    const rules = f.auto_populate ?? []
                                    if (rules.length === 0) return
                                    const patch: Record<string, string> = { [f.name]: opt.value }
                                    for (const r of rules) {
                                      if (!r.target_field_name || !r.source_column) continue
                                      let src: unknown
                                      if (r.source_column === 'value') src = opt.value
                                      else if (r.source_column === 'label') src = opt.label
                                      else src = opt.extras?.[r.source_column]
                                      if (src == null) continue
                                      patch[r.target_field_name] = String(src)
                                    }
                                    updateRowCells(rowIdx, patch)
                                  }}
                                />
                              ) : isCurrency ? (
                                <div className="relative">
                                  <span className="absolute left-2 top-1/2 -translate-y-1/2 text-xs text-muted-foreground pointer-events-none">$</span>
                                  <input
                                    type="number"
                                    step="0.01"
                                    value={row[f.name] ?? ''}
                                    onChange={(e) => updateCell(rowIdx, f.name, e.target.value)}
                                    placeholder="0.00"
                                    className="h-7 w-full min-w-[80px] pl-5 pr-2 text-xs bg-background border border-input rounded text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
                                  />
                                </div>
                              ) : (
                                <input
                                  type={inputType[f.field_type] ?? 'text'}
                                  value={row[f.name] ?? ''}
                                  onChange={(e) => updateCell(rowIdx, f.name, e.target.value)}
                                  placeholder={f.name}
                                  className="h-7 w-full min-w-[80px] px-2 text-xs bg-background border border-input rounded text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
                                />
                              )}
                            </td>
                          )
                        })}
                        <td className="px-1 py-1">
                          <button
                            onClick={() => removeRow(rowIdx)}
                            className="p-1 rounded text-muted-foreground/40 hover:text-destructive transition-colors"
                          >
                            <Trash2 className="h-3 w-3" />
                          </button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
            <button
              onClick={addRow}
              className="mt-2 flex items-center gap-1.5 text-xs text-primary hover:text-primary/80 transition-colors"
            >
              <Plus className="h-3.5 w-3.5" />
              Add Row
            </button>
          </>
        )}
      </div>
    </div>
  )
}

// ── Page ────────────────────────────────────────────────────────────────────

export function FormEntryPage() {
  const { orgId, appId, formId } = useParams<{ orgId: string; appId: string; formId: string }>()
  const navigate = useNavigate()
  const [values, setValues] = useState<Record<string, string>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [selectedTabIdx, setSelectedTabIdx] = useState(0)
  const [submitted, setSubmitted] = useState(false)
  const [formulaValues, setFormulaValues] = useState<Record<string, unknown>>({})
  // Edit mode: when set, submits update this record instead of creating a new
  // one. Set by picking a record from the search dropdown.
  const [recordId, setRecordId] = useState<string | null>(null)
  // Snapshot of `values` as last loaded/saved. The switcher compares against
  // it to know whether leaving this record would throw work away — the old
  // search dropdown had no such check and overwrote edits silently.
  const [baseline, setBaseline] = useState<Record<string, string>>({})
  const previewTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  const { data: form } = useQuery({
    queryKey: ['form', formId],
    queryFn: () => formsApi.get(orgId!, appId!, formId!),
    enabled: !!formId,
  })

  const { data: formFields = [] } = useQuery({
    queryKey: ['form-fields', formId],
    queryFn: () => formsApi.listFields(orgId!, appId!, formId!),
    enabled: !!formId,
  })

  // Visibility-kind rules bound to this form's fields — server returns a
  // map of form_field_id → list of structured predicates. Cached for a
  // few seconds since visibility runs on every keystroke and refetching
  // would be wasteful.
  const { data: ruleVisibilityByFf = {} } = useQuery({
    queryKey: ['form-visibility-rules', formId],
    queryFn: () => rulesApi.getFormVisibilityRules(formId!),
    enabled: !!formId,
    staleTime: 30_000,
  })

  const { data: table } = useQuery({
    queryKey: ['table', form?.table_id],
    queryFn: () => tablesApi.get(orgId!, form!.table_id),
    enabled: !!form?.table_id,
    staleTime: 0,

    // Link columns render like native user / lookup / relation columns.
    select: renderedTable,
  })

  const { data: myMembership } = useQuery({
    queryKey: ['my-membership', appId],
    queryFn: () => membersApi.myMembership(appId!),
    enabled: !!appId,
    staleTime: 300_000,
  })
  const currentRoleId = myMembership?.role_id ?? null

  // DataGrid attachments — replaces the deprecated child_sections feature.
  // Each attachment embeds a DataGrid scoped to the current parent record.
  const attachments: DataGridAttachment[] = (form?.data_grid_attachments as DataGridAttachment[] | undefined) ?? []

  // Need relationships + tables to resolve attachments → fk_column / labels.
  const { data: designerLayout } = useQuery({
    queryKey: ['designer-layout', orgId, appId],
    queryFn: () => designerApi.getLayout(orgId!, appId!),
    enabled: !!orgId && !!appId && attachments.length > 0,
    staleTime: 60_000,
  })
  const allRelationships: TableRelationship[] = (designerLayout as { relationships?: TableRelationship[] } | undefined)?.relationships ?? []
  const { data: allTables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId && attachments.length > 0,
    staleTime: 60_000,
  })

  /** Resolve an attachment to the child table and FK column its rows need.
   *  Child is whichever side of the relationship isn't this form's table —
   *  the same permissive rule FormBuilderPage uses. */
  const resolveChild = (attachment: DataGridAttachment) => {
    const rel = allRelationships.find((r) => r.id === attachment.relationship_id)
    if (!rel || !rel.fk_column_name) return null
    const childTableId = rel.from_table_id === form?.table_id ? rel.to_table_id : rel.from_table_id
    return { rel, childTableId, fkColumn: rel.fk_column_name }
  }

  // Child rows entered before the parent exists. Buffered here, POSTed once
  // the parent save returns an id.
  const qc = useQueryClient()
  const { stagedChildren, setRowsFor, stagedCount, clearStaged, commitStagedChildren } = useStagedChildren()
  // Rows whose first save failed, keyed by attachment id. Handed back to the
  // grid as ordinary staged rows so the user fixes and retries only those.
  const [failedChildRows, setFailedChildRows] = useState<Record<string, Record<string, unknown>[]>>({})
  // Bumped alongside `failedChildRows` to force the child grids to remount —
  // `initialStagedRows` seeds once per mount by design.
  const [childRetryKey, setChildRetryKey] = useState(0)
  // Partial-failure notice: the parent saved, some of its children didn't.
  const [childSaveError, setChildSaveError] = useState<string | null>(null)

  // Formula preview: map field_id values → field_name values, call backend, update formulaValues
  const refreshFormulas = useCallback((currentValues: Record<string, string>, tableFields: typeof table) => {
    if (!tableFields || !form?.table_id) return
    const hasFormulaFields = tableFields.fields.some(f => f.field_type === 'formula')
    if (!hasFormulaFields) return

    if (previewTimerRef.current) clearTimeout(previewTimerRef.current)
    previewTimerRef.current = setTimeout(async () => {
      // Build field_name → value map from field_id → value
      const namedValues: Record<string, unknown> = {}
      for (const [fieldId, val] of Object.entries(currentValues)) {
        const field = tableFields.fields.find(f => f.id === fieldId)
        if (field && field.field_type !== 'formula') namedValues[field.name] = val
      }
      try {
        const result = await tablesApi.formulaPreview(form!.table_id, namedValues)
        setFormulaValues(result)
      } catch { /* silent — preview is best-effort */ }
    }, 300)
  }, [form?.table_id])

  useEffect(() => {
    if (table) refreshFormulas(values, table)
  }, [values, table, refreshFormulas])

  const isEditMode = !!recordId

  // Single Submit mutation — branches on the form's success_config:
  //   - 'redirect' : window.location → redirect_url.
  //   - 'message'  : show the Submitted success screen.
  //   - 'stay'     : keep the user on the form, switch into edit mode for
  //                  the new record id so further submits become updates,
  //                  flash the "Saved" pill.
  const submitMutation = useMutation({
    mutationFn: () => formsApi.submit(
      orgId!, appId!, formId!, values, {},
      recordId ?? undefined,
    ),
    onSuccess: async (result) => {
      // What's on screen is now what's stored, so the switcher stops warning.
      setBaseline(values)
      setChildSaveError(null)
      const newId = (result as { id?: string } | null)?.id
      const parentId = recordId ?? newId

      // Staged child rows go in only after the parent exists — they need its
      // id for their FK. The parent is already committed at this point, so a
      // child failure can't be rolled back: the failed rows come back as
      // staged rows on an edit-mode grid instead, and nothing is lost.
      let childFailure: string | null = null
      if (stagedCount > 0 && parentId && orgId) {
        const plans: ChildCommitPlan[] = []
        for (const a of attachments) {
          if (!stagedChildren[a.id]?.length) continue
          const child = resolveChild(a)
          if (child) plans.push({ attachmentId: a.id, childTableId: child.childTableId, fkColumn: child.fkColumn })
        }
        const res = await commitStagedChildren(qc, orgId, parentId, plans)
        clearStaged()
        setFailedChildRows(res.failedRows)
        // Always remount the grids, not just on failure: the rows they still
        // hold staged have just been POSTed, and a grid that kept them would
        // show phantom "new" rows a second Save could duplicate. The remount
        // re-seeds only what actually failed.
        setChildRetryKey((n) => n + 1)
        if (res.failed > 0) childFailure = partialChildFailureMessage(res)
      }

      const cfg = form?.success_config
      // A partial child failure keeps the user on the form no matter what the
      // success config says — redirecting away would strand the unsaved rows.
      if (!childFailure && cfg?.type === 'redirect' && cfg.redirect_url) {
        window.location.href = cfg.redirect_url
        return
      }
      if (childFailure) {
        if (newId && !recordId) setRecordId(newId)
        setChildSaveError(childFailure)
        return
      }
      if (cfg?.type === 'stay') {
        // Capture the new record id so further submits update it.
        if (newId && !recordId) setRecordId(newId)
        // A toast, not the old render-time `Date.now() - savedAt < 2500`
        // pill: that pill only disappeared when something else happened to
        // re-render the page, so it could sit there indefinitely.
        toast({ title: recordId ? 'Record updated' : 'Record saved' })
        return
      }
      setSubmitted(true)
    },
  })

  // Unsaved-work check for the record switcher. Compares every key either side
  // knows about, so both an edited field and a newly filled one count.
  // Per-field unsaved check. `isDirty` is the any() of this; the per-field
  // answer also drives the warning rail on each changed field's wrapper.
  // Only in edit mode: the marker means "differs from what's stored", and in
  // create mode nothing is stored yet, so every filled field would carry one.
  const isFieldDirty = (fieldId: string) =>
    isEditMode && (values[fieldId] ?? '') !== (baseline[fieldId] ?? '')
  const isDirty = (() => {
    // Child rows entered before the parent exists are unsaved work too —
    // leaving the form would drop them silently.
    if (stagedCount > 0) return true
    for (const k of new Set([...Object.keys(values), ...Object.keys(baseline)])) {
      if ((values[k] ?? '') !== (baseline[k] ?? '')) return true
    }
    return false
  })()

  // Same tab-close guard the DataGrid has — the form holds the same kind of
  // unsaved work and had none.
  useUnsavedGuard(isDirty)

  const { registerField, focusField } = useFieldAnchors()

  // Reset back to create mode — clears values, child rows, errors, selected
  // record id. Called by the "New" button.
  const resetForm = () => {
    // Re-apply create defaults (resolved fresh, so {{uuid}}/{{now}} are new).
    setValues(computeDefaults({}))
    setBaseline({})
    setRecordId(null)
    setErrors({})
    setSubmitted(false)
    clearStaged()
    setFailedChildRows({})
    setChildSaveError(null)
    // Remount the child grids so they come back empty rather than still
    // holding the rows staged for the record we just left.
    setChildRetryKey((n) => n + 1)
  }

  // Pull a record into the form for editing. Mirrors InlineFormWidget's
  // mapping (column name → form_field_id key) so submit can write back
  // through the form's update path.
  const loadRecord = async (rid: string) => {
    if (!form || !table) return
    try {
      const record = await tablesApi.getRecord(orgId!, form.table_id, rid)
      const next: Record<string, string> = {}
      for (const ff of formFields) {
        const tableField = table.fields.find((f) => f.id === ff.field_id)
        if (!tableField) continue
        const v = (record as Record<string, unknown>)[tableField.name]
        next[ff.field_id] = v == null ? '' : String(v)
      }
      setValues(next)
      setBaseline(next)
      setRecordId(rid)
      setSubmitted(false)
      setErrors({})
      // Anything staged for the record we're leaving belongs to that record,
      // not this one.
      clearStaged()
      setFailedChildRows({})
      setChildSaveError(null)
      setChildRetryKey((n) => n + 1)
    } catch {
      // Ignore — the search dropdown stays open so the user can try again.
    }
  }

  const submitError: string | null = submitMutation.error
    ? ((submitMutation.error as Error).message || 'Submission failed. Please try again.')
    : null

  const sortedFields = [...formFields].sort((a, b) => a.display_order - b.display_order)
  const tabs: FormTab[] = (form?.steps_config as FormTab[] | null | undefined) ?? []
  const hasTabs = tabs.length > 0
  const successMsg = form?.success_config?.message ?? 'Your response has been recorded.'
  const submitLabel = form?.success_config?.submit_label?.trim()
    || (isEditMode ? 'Update' : 'Submit')

  // Edit-mode badge text — prefers the first non-empty, non-system field
  // value (a short, human label like "Acme Inc.") so the user can see which
  // record they're editing at a glance. Falls back to the truncated UUID
  // when nothing usable is filled in yet.
  const recordSummary = (() => {
    if (!recordId) return ''
    if (!table) return 'Untitled record'
    // Same naming as the record page: the title column, then the first filled
    // field that isn't an id column (a relationship's FK holds a UUID).
    // The form's record picker title (Settings › Record picker) first.
    const pickerTitle = form?.layout_config?.picker?.title_field?.toLowerCase()
    const named = (pickerTitle ? table.fields.find((f) => f.name.toLowerCase() === pickerTitle) : undefined)
      ?? titleColumn(table)
    const titled = named ? values[named.id] : undefined
    if (titled != null && String(titled).trim() !== '') return String(titled).slice(0, 40)
    for (const ff of sortedFields) {
      const tf = table.fields.find((f) => f.id === ff.field_id)
      if (!tf || tf.is_system || isIdColumn(tf)) continue
      const v = values[ff.field_id]
      if (v != null && String(v).trim() !== '') return String(v).slice(0, 40)
    }
    return 'Untitled record'
  })()

  // Clamp the selected tab index in-render if tabs were removed underneath it
  // (avoids a setState-in-effect dance).
  // Record-page layout: grid-only tabs move below the fields (formLayout.ts),
  // so only tabs holding fields stay in the header strip.
  const layout = relatedLayout(form as Pick<Form, 'steps_config' | 'layout_config'> | undefined, sortedFields, attachments)
  const headerTabs = layout.below ? layout.fieldTabs : tabs.map((_, idx) => idx)
  const effectiveTabIdx = !hasTabs
    ? 0
    : headerTabs.includes(selectedTabIdx) ? selectedTabIdx : (headerTabs[0] ?? 0)

  const tabFields = hasTabs
    ? sortedFields.filter((ff) => (ff.step_number ?? 0) === effectiveTabIdx)
    : sortedFields
  // form_field.id → underlying table_field.id, used by visibility rules
  // that target *other* fields via targets_json.
  const ffToTableField: Record<string, string> = Object.fromEntries(
    sortedFields.map((ff) => [ff.id, ff.field_id]),
  )
  const visibleTabFields = tabFields.filter((ff) => isVisible(ff, values, ruleVisibilityByFf, ffToTableField, currentRoleId))

  // "3 of 8 required" for the sticky bar. Counted across the whole form, not
  // just the open tab: the number is there to answer "can I submit yet", and
  // the answer depends on tabs the user isn't looking at. Required-ness uses
  // the same form-override-or-table-field rule validateField does.
  const requiredStats = (() => {
    let filled = 0
    let total = 0
    for (const ff of sortedFields) {
      if (!isVisible(ff, values, ruleVisibilityByFf, ffToTableField, currentRoleId)) continue
      const tf = table?.fields.find((f) => f.id === ff.field_id)
      if (!(ff.is_required || tf?.is_required)) continue
      total++
      const v = values[ff.field_id]
      if (v != null && String(v).trim() !== '') filled++
    }
    return { filled, total }
  })()

  // ── Voice fill ──────────────────────────────────────────────────────────────
  // Fillable fields on the active tab (scalar types only; pickers/computed
  // fields are skipped). Built from visibleTabFields so voice fill targets
  // exactly what the user currently sees.
  const fillableVoiceFields: VoiceFieldMeta[] = visibleTabFields
    .filter((ff) => {
      if (ff.is_readonly) return false
      const tf = table?.fields.find((f) => f.id === ff.field_id)
      if (!tf || tf.is_readonly || tf.is_system || tf.is_primary_key) return false
      return FILLABLE_VOICE_TYPES.has(ff.field_type_override ?? tf.field_type)
    })
    .map((ff) => {
      const tf = table?.fields.find((f) => f.id === ff.field_id)
      return {
        field_id: ff.field_id,
        label: fieldLabel(ff, tf),
        field_type: ff.field_type_override ?? tf?.field_type ?? 'text',
        options: [],
      }
    })

  const {
    supported: voiceSupported,
    isRecording: voiceRecording,
    isParsing: voiceParsing,
    error: voiceError,
    start: voiceStart,
    stop: voiceStop,
  } = useVoiceFormFill({
    appId: appId!,
    fields: fillableVoiceFields,
    onApplyPatch: (patch) => {
      setValues((prev) => ({ ...prev, ...patch }))
      setErrors((prev) => {
        const e = { ...prev }
        for (const k of Object.keys(patch)) delete e[k]
        return e
      })
    },
  })
  const showVoice = voiceSupported && (typeof navigator === 'undefined' || navigator.onLine)

  const tabAttachments = layout.below
    ? [
        ...attachments.filter((a) => !layout.related.includes(a) && (a.tab_index ?? null) === effectiveTabIdx),
        ...layout.related,
      ]
    : hasTabs
      ? attachments.filter((a) => (a.tab_index ?? null) === effectiveTabIdx)
      : attachments

  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    if (params.size > 0) {
      const prefill: Record<string, string> = {}
      sortedFields.forEach((ff) => {
        const tf = table?.fields.find((f) => f.id === ff.field_id)
        const name = tf?.name ?? ff.field_id
        if (params.has(name)) prefill[ff.field_id] = params.get(name)!
      })
      if (Object.keys(prefill).length > 0) setValues((prev) => ({ ...prefill, ...prev }))
    }
  }, [table, sortedFields.length])

  // Apply field-level defaults on first load (create mode). Skips fields that
  // already have a value from URL prefill or prior user input.
  // Read from the store — AppShell calls useAuth() which fetches /users/me and
  // writes it into the store via setUser(), so by the time the form is usable
  // the store is populated. We also read token to know if we're authenticated.
  const token = useAuthStore((s) => s.token)
  const storeUser = useAuthStore((s) => s.user)
  const currentUserId = storeUser?.id ?? null

  // Fallback: if the store user isn't set yet, fetch /users/me directly.
  // Shares the ['me'] cache with AppShell so there's no extra network request.
  const { data: meUser } = useQuery({
    queryKey: ['me'],
    queryFn: () => import('@/api/auth').then((m) => m.authApi.me()),
    staleTime: 300_000,
    enabled: !!token && !currentUserId,
  })
  const currentUser = storeUser ?? meUser ?? null

  const { data: formDefaultRules = [] } = useQuery({
    queryKey: ['form-default-rules', formId],
    queryFn: () => rulesApi.getFormDefaultRules(formId!),
    enabled: !!formId,
    staleTime: 30_000,
  })

  // Create-mode defaults (rule defaults, then field defaults, then name/email
  // of a defaulted user column). Only empty fields are filled, so URL
  // prefill and anything the user typed always win. Re-runs as the user /
  // rules load; also used by "New" and "Submit another".
  const computeDefaults = (current: Record<string, string>): Record<string, string> => {
    if (!table) return {}
    const onForm = new Set(sortedFields.map((ff) => ff.field_id))
    return computeCreateDefaults({
      entries: formDefaultRules,
      fields: table.fields,
      keyFor: (f) => (onForm.has(f.id) ? f.id : null),
      values: current,
      currentUser,
    })
  }

  useEffect(() => {
    if (!table || recordId) return
    // Seed defaults from async config (table, rules, user) — the functional
    // update only fills still-empty fields, so it converges.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setValues((prev) => {
      const patch = computeDefaults(prev)
      return Object.keys(patch).length > 0 ? { ...prev, ...patch } : prev
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [table, sortedFields.length, formDefaultRules, currentUser?.id, recordId])

  // Returns the error map rather than a boolean: the caller needs to know
  // *which* field failed to route the user there, and reading `errors` back
  // out of state in the same tick would see the pre-setState value.
  const validateFields = (fields: FormField[]): Record<string, string> => {
    const newErrors: Record<string, string> = {}
    for (const ff of fields) {
      if (!isVisible(ff, values, ruleVisibilityByFf, ffToTableField, currentRoleId)) continue
      const tableField = table?.fields.find((f) => f.id === ff.field_id)
      const err = validateField(ff, values[ff.field_id] ?? '', tableField)
      if (err) newErrors[ff.field_id] = err
    }
    setErrors(newErrors)
    return newErrors
  }

  /** Take the user to a field: switch to its tab first if the form has tabs,
   *  then scroll it into view and focus it. Shared by a failed submit and the
   *  sticky bar's error chip. */
  const goToField = (fieldId: string) => {
    const ff = sortedFields.find((f) => f.field_id === fieldId)
    if (hasTabs && ff) setSelectedTabIdx(ff.step_number ?? 0)
    // A tab switch remounts the field, so the anchor for it doesn't exist
    // until after that render — hence the deferral.
    window.setTimeout(() => focusField(fieldId), 0)
  }

  /** The first error in display order, not in object-key order — "first" has
   *  to mean what the user sees, or the jump lands somewhere arbitrary. */
  const firstErrorFieldId = (errs: Record<string, string>): string | undefined =>
    sortedFields.find((ff) => errs[ff.field_id])?.field_id

  const doSubmit = () => {
    const allVisible = sortedFields.filter((ff) => isVisible(ff, values, ruleVisibilityByFf, ffToTableField, currentRoleId))
    const newErrors = validateFields(allVisible)
    if (Object.keys(newErrors).length > 0) {
      const firstErrId = firstErrorFieldId(newErrors)
      if (firstErrId) goToField(firstErrId)
      return
    }
    submitMutation.mutate()
  }

  const handleFormSubmit = (e: React.FormEvent) => {
    e.preventDefault()
  }

  // ── Success screen ────────────────────────────────────────────────────────
  if (submitted) {
    return (
      <div className="py-16 text-center">
        <CheckCircle2 className="h-12 w-12 text-success mx-auto mb-4" />
        <h2 className="text-xl font-semibold text-foreground mb-2">Submitted!</h2>
        <p className="text-sm text-muted-foreground mb-6 max-w-sm mx-auto">{successMsg}</p>
        <div className="flex justify-center gap-3">
          <Button variant="outline" onClick={() => { setValues(computeDefaults({})); setErrors({}); setSelectedTabIdx(0); setSubmitted(false) }}>
            Submit another
          </Button>
          <Button onClick={() => navigate(`/orgs/${orgId}/tables/${form?.table_id}`)}>
            View records
          </Button>
        </div>
      </div>
    )
  }

  // ── Form ─────────────────────────────────────────────────────────────────
  return (
    <AttachmentAppProvider value={appId}>
    <div className="w-full">
      {/* Header */}
      <div className="flex items-center gap-3 mb-8">
        <button onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/forms/${formId}`)} className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors">
          <ArrowLeft className="h-4 w-4" />
        </button>
        <div className="flex-1">
          <div className="flex items-center gap-2">
            <h1 className="text-xl font-semibold text-foreground">{form?.name ?? 'Form'}</h1>
            {table && <Badge variant="secondary">{table.name}</Badge>}
          </div>
          {form?.description && <p className="text-sm text-muted-foreground mt-0.5">{form.description}</p>}
        </div>
      </div>

      {sortedFields.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border py-16 text-center">
          <p className="text-sm text-muted-foreground">No fields configured for this form.</p>
          <Button variant="outline" size="sm" className="mt-4" onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/forms/${formId}`)}>Go to Form Builder</Button>
        </div>
      ) : (() => {
        const actionButtons = (
          <div className="flex items-center gap-2">
            {/* Status sits next to the button the user is about to press. The
                failure banner is at the bottom of a long scrolling body, which
                is off-screen at exactly the moment it matters. */}
            <ErrorSummaryChip
              count={Object.keys(errors).length}
              onJump={() => {
                const first = firstErrorFieldId(errors)
                if (first) goToField(first)
              }}
            />
            {Object.keys(errors).length === 0 && <RequiredCounter filled={requiredStats.filled} total={requiredStats.total} />}
            {voiceError && (
              <span className="text-xs text-destructive max-w-[200px] truncate" title={voiceError}>
                {voiceError}
              </span>
            )}
            {showVoice && (
              <button
                type="button"
                onClick={voiceRecording ? voiceStop : voiceStart}
                disabled={voiceParsing}
                aria-pressed={voiceRecording}
                title={voiceRecording ? 'Stop & fill form from speech' : voiceParsing ? 'Processing…' : 'Fill the form by voice'}
                className={
                  voiceRecording
                    ? 'inline-flex items-center gap-1.5 rounded-md border border-destructive/60 bg-destructive/10 text-destructive animate-pulse px-2.5 py-1.5 text-xs font-medium'
                    : voiceParsing
                    ? 'inline-flex items-center gap-1.5 rounded-md border border-border bg-muted/40 text-muted-foreground px-2.5 py-1.5 text-xs font-medium'
                    : 'inline-flex items-center gap-1.5 rounded-md border border-border bg-background text-muted-foreground hover:text-foreground hover:border-primary/40 px-2.5 py-1.5 text-xs font-medium transition-colors'
                }
              >
                <Mic className="h-3.5 w-3.5" />
                {voiceRecording ? 'Stop' : voiceParsing ? '…' : 'Voice'}
              </button>
            )}
            <Button variant="outline" size="sm" type="button" onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/forms/${formId}`)}>
              Cancel
            </Button>
            <Button size="sm" type="button" onClick={doSubmit} isLoading={submitMutation.isPending}>
              {submitLabel}
            </Button>
          </div>
        )
        return (
        // Ctrl/Cmd+Enter and Ctrl/Cmd+S submit. A synthetic handler, not a
        // native listener: an embedded child grid claims Ctrl+S for its own
        // pending rows, and only another synthetic handler honours the
        // stopPropagation it does that with.
        <div className="rounded-lg border border-border bg-card overflow-hidden" onKeyDown={submitHotkeyHandler(doSubmit)}>
          {/* One sticky header band: which record is open, the tabs, and the
              actions — all on a single row. The record picker is a button
              rather than a full-width search input, which is what frees the
              row the search box used to occupy for itself. Uses bg-surface so
              the band reads as a distinct header on top of the card body. */}
          <div className="sticky top-0 z-20 px-3 pt-2 bg-surface/95 backdrop-blur border-b border-border">
            <div className="flex items-end gap-3">
              <div className="shrink-0 pb-1.5">
                <RecordSwitcher
                  orgId={orgId!}
                  tableId={form?.table_id}
                  table={table}
                  recordId={recordId}
                  recordLabel={recordSummary}
                  picker={form?.layout_config?.picker}
                  isDirty={isDirty}
                  onSelect={(rid) => { void loadRecord(rid) }}
                  onNew={resetForm}
                  hotkey
                  className="w-60"
                />
              </div>

              {hasTabs && headerTabs.length > (layout.below ? 1 : 0) && (
                <div className="flex flex-wrap gap-1 flex-1 min-w-0">
                  {tabs.map((tab, idx) => {
                    if (!headerTabs.includes(idx)) return null
                    const isActive = effectiveTabIdx === idx
                    const hasError = sortedFields.some(
                      (ff) => (ff.step_number ?? 0) === idx && errors[ff.field_id],
                    )
                    return (
                      <button
                        key={tab.id}
                        type="button"
                        onClick={() => setSelectedTabIdx(idx)}
                        className={`flex items-center gap-1.5 px-3 py-2 text-sm font-medium border-b-2 -mb-px transition-colors ${
                          isActive
                            ? 'border-primary text-primary'
                            : 'border-transparent text-muted-foreground hover:text-foreground'
                        }`}
                      >
                        {/* Tab label only. The field/child counts that used to
                            sit here ("3", "0+1") are an authoring statistic —
                            they tell someone laying the form out how full each
                            tab is, and they mean nothing to the person filling
                            it in. The Form Builder's tab strip still shows
                            them. The error dot stays: that one IS for the
                            person filling it in. */}
                        <span>{tab.label}</span>
                        {hasError && <span className="h-1.5 w-1.5 rounded-full bg-destructive shrink-0" title="Has errors" />}
                      </button>
                    )
                  })}
                </div>
              )}

              <div className={`shrink-0 pb-1.5${hasTabs ? '' : ' ml-auto'}`}>
                {actionButtons}
              </div>
            </div>
          </div>

          {/* Form body — padded inside the card. Form fields render directly
              on the card body since the outer card is already providing the
              bordered surface. */}
          <div className="p-6 space-y-6 min-w-0">
            <form onSubmit={handleFormSubmit}>
              <div className={FORM_GRID_CLASS}>
                {visibleTabFields.map((ff) => {
                  const tableField = table?.fields.find((f) => f.id === ff.field_id)
                  const colClass = fieldColClass(ff.col_span, ff.field_type_override ?? tableField?.field_type)
                  return (
                    <div
                      key={ff.id}
                      ref={registerField(ff.field_id)}
                      className={cn(colClass, isFieldDirty(ff.field_id) && DIRTY_FIELD_CLASS)}
                    >
                      <FieldInput
                        ff={ff}
                        tableField={tableField}
                        value={values[ff.field_id] ?? ''}
                        onChange={(v) => {
                          setValues((prev) => ({ ...prev, [ff.field_id]: v }))
                          if (errors[ff.field_id]) setErrors((prev) => { const e = { ...prev }; delete e[ff.field_id]; return e })
                        }}
                        error={errors[ff.field_id]}
                        formulaValue={tableField ? formulaValues[tableField.name] : undefined}
                        orgId={orgId}
                        fieldIdByName={(n) => table?.fields.find((f) => f.name === n)?.id}
                        onApplyMap={(patch) => {
                          // Picking a lookup option refreshes the mapped target
                          // fields to that row's values (same as the DataGrid
                          // lookup pick — re-picking updates them).
                          setValues((prev) => ({ ...prev, ...patch }))
                          setErrors((prev) => {
                            const e = { ...prev }
                            for (const k of Object.keys(patch)) delete e[k]
                            return e
                          })
                        }}
                      />
                    </div>
                  )
                })}
                {visibleTabFields.length === 0 && hasTabs && (
                  <p className={cn(fieldColClass(4), 'text-sm text-muted-foreground italic')}>No fields on this tab.</p>
                )}
              </div>
            </form>

            {/* Visual separator between the form fields and the embedded
                related grids, so users see them as distinct sections. */}
            {tabAttachments.length > 0 && <hr className="border-border my-2" />}

            {/* Embedded DataGrids for each related table. In edit mode each is
                scoped to the parent record; in create mode there is no parent
                id yet, so the grid stages its rows and this page POSTs them
                after its own save returns one. */}
            {tabAttachments.map((attachment) => {
              const child = resolveChild(attachment)
              if (!child) return null
              const childTable = allTables.find((t) => t.id === child.childTableId)
              const byTab = attachment.tab_index != null ? tabs[attachment.tab_index]?.label : null
              const label = attachment.label || byTab || childTable?.display_name || childTable?.name || 'Related records'
              const retry = failedChildRows[attachment.id]
              return (
                <ChildGridSection
                  // Remounting is what re-seeds the retry rows — see
                  // `initialStagedRows` on the grid.
                  key={`${attachment.id}:${childRetryKey}`}
                  attachmentId={attachment.id}
                  label={label}
                  orgId={orgId}
                  appId={appId}
                  gridId={attachment.data_grid_id}
                  parentRecordId={recordId ?? undefined}
                  parentFkColumn={child.fkColumn}
                  recordPageId={attachment.record_page_id}
                  deferCreate={!recordId}
                  onStagedRowsChange={!recordId ? setRowsFor(attachment.id) : undefined}
                  initialStagedRows={retry}
                  errorNote={retry?.length ? `${retry.length} row${retry.length === 1 ? '' : 's'} not saved` : null}
                />
              )
            })}

            {(submitError || childSaveError) && (
              <div className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2.5">
                <p className="text-sm font-medium text-destructive">
                  {submitError ? 'Submission failed' : 'Related rows not saved'}
                </p>
                <p className="text-xs text-destructive/80 mt-0.5">{submitError ?? childSaveError}</p>
              </div>
            )}
          </div>
        </div>
        )
      })()}
    </div>
    </AttachmentAppProvider>
  )
}
