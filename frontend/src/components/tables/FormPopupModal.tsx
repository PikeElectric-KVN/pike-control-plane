import React, { useState, useEffect, useMemo } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { AlignLeft, MessageSquare, History, Send, Trash2, ChevronDown, ChevronRight, Layers, Mic } from 'lucide-react'
import { formsApi } from '@/api/forms'
import { tablesApi } from '@/api/tables'
import { commentsApi } from '@/api/recordComments'
import { CommentBodyText } from '@/components/records/CommentBodyText'
import { auditApi } from '@/api/audit'
import { rulesApi } from '@/api/rules'
import { computeCreateDefaults } from '@/utils/formDefaults'
import { renderedTable } from '@/utils/links'
import { useAuthStore } from '@/store/authStore'
import { FieldInput } from '@/pages/forms/FormEntryPage'
import {
  FORM_GRID_CLASS, fieldColClass, DIRTY_FIELD_CLASS, useUnsavedGuard,
  useFieldAnchors, submitHotkeyHandler,
} from '@/components/forms/formLayout'
import { ErrorSummaryChip, RequiredCounter } from '@/components/forms/FormStatusChips'
import { cn } from '@/utils/cn'
import { ChildGridSection } from '@/components/forms/ChildGridSection'
import { useStagedChildren, partialChildFailureMessage, type ChildCommitPlan } from '@/components/forms/stagedChildren'
import { designerApi } from '@/api/designer'
import { Modal } from '@/components/ui/modal'
import { Button } from '@/components/ui/button'
import { useVoiceFormFill, FILLABLE_VOICE_TYPES } from '@/hooks/useVoiceFormFill'
import type { VoiceFieldMeta } from '@/api/ai'
import type { Field, FormField, FormTab, ValidationRule, VisibilityCondition, TableRelationship } from '@/types'
import type { DataGridAttachment } from '@/types/form'
import { fieldLabel } from '@/utils/formLayout'

type PopupTab = 'form' | 'comments' | 'history'

// ── Visibility & validation (mirrors FormEntryPage) ───────────────────────────

function isVisible(ff: FormField, values: Record<string, string>): boolean {
  const cond = ff.visibility_condition
  if (!cond || !cond.field_id) return true
  const val = values[cond.field_id] ?? ''
  switch (cond.operator as VisibilityCondition['operator']) {
    case 'eq': return val === cond.value
    case 'neq': return val !== cond.value
    case 'not_empty': return val.trim() !== ''
    case 'empty': return val.trim() === ''
    default: return true
  }
}

function validateField(ff: FormField, value: string, tableField?: Field): string | null {
  const required = ff.is_required || tableField?.is_required
  if (required && !value.trim()) return 'This field is required'
  const rules: ValidationRule[] = ff.validation_rules ?? []
  for (const rule of rules) {
    switch (rule.type) {
      case 'min_length':
        if (value.length < Number(rule.value)) return rule.message || `Minimum ${rule.value} characters`
        break
      case 'max_length':
        if (value.length > Number(rule.value)) return rule.message || `Maximum ${rule.value} characters`
        break
      case 'min':
        if (Number(value) < Number(rule.value)) return rule.message || `Minimum value is ${rule.value}`
        break
      case 'max':
        if (Number(value) > Number(rule.value)) return rule.message || `Maximum value is ${rule.value}`
        break
      case 'regex':
        try {
          if (!new RegExp(rule.value).test(value)) return rule.message || 'Invalid format'
        } catch { /* invalid regex — skip */ }
        break
    }
  }
  return null
}

// ── Helper sub-components ─────────────────────────────────────────────────────

function timeAgo(dateStr: string): string {
  const diff = Date.now() - new Date(dateStr).getTime()
  const mins = Math.floor(diff / 60000)
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins}m ago`
  const hrs = Math.floor(mins / 60)
  if (hrs < 24) return `${hrs}h ago`
  return `${Math.floor(hrs / 24)}d ago`
}

function PopupCommentsSection({ tableId, recordId }: { tableId: string; recordId: string }) {
  const { user } = useAuthStore()
  const qc = useQueryClient()
  const [text, setText] = useState('')

  const { data: comments = [], isLoading } = useQuery({
    queryKey: ['comments', tableId, recordId],
    queryFn: () => commentsApi.list(tableId, recordId),
    enabled: !!tableId && !!recordId,
  })

  const createMutation = useMutation({
    mutationFn: (content: string) => commentsApi.create(tableId, recordId, content),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['comments', tableId, recordId] })
      setText('')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (commentId: string) => commentsApi.delete(commentId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['comments', tableId, recordId] }),
  })

  return (
    <div className="flex flex-col" style={{ minHeight: 300 }}>
      <div className="flex-1 overflow-y-auto py-3 space-y-3">
        {isLoading && (
          <div className="space-y-2">
            {[1, 2].map((i) => <div key={i} className="h-12 rounded bg-muted/40 animate-pulse" />)}
          </div>
        )}
        {!isLoading && comments.length === 0 && (
          <div className="py-8 text-center text-muted-foreground">
            <MessageSquare className="h-8 w-8 mx-auto mb-2 opacity-25" />
            <p className="text-sm">No comments yet</p>
          </div>
        )}
        {comments.map((comment: any) => (
          <div key={comment.id} className="group flex items-start gap-2.5">
            <div className="h-7 w-7 rounded-full bg-primary/20 flex items-center justify-center shrink-0 mt-0.5">
              <span className="text-[10px] font-bold text-primary uppercase">
                {(comment.user_name ?? '?')[0]}
              </span>
            </div>
            <div className="flex-1 min-w-0">
              <div className="flex items-baseline gap-2 mb-0.5">
                <span className="text-xs font-medium text-foreground">{comment.user_name ?? 'Unknown'}</span>
                <span className="text-[10px] text-muted-foreground">{timeAgo(comment.created_at)}</span>
              </div>
              <p className="text-sm text-foreground/90 break-words">
                {/* Mentions and attachments are stored as tokens, so a raw render
                    would show `@[Name](id)` here while the record panel shows a chip. */}
                <CommentBodyText content={comment.content} />
              </p>
            </div>
            {comment.user_id === user?.id && (
              <button
                type="button"
                onClick={() => deleteMutation.mutate(comment.id)}
                className="opacity-0 group-hover:opacity-100 transition-opacity text-muted-foreground hover:text-destructive shrink-0"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        ))}
      </div>
      <form
        onSubmit={(e) => { e.preventDefault(); if (text.trim()) createMutation.mutate(text.trim()) }}
        className="border-t border-border pt-3 flex gap-2"
      >
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Add a comment…"
          className="flex-1 text-sm bg-muted/30 rounded-md px-3 py-1.5 outline-none focus:ring-1 focus:ring-ring text-foreground placeholder:text-muted-foreground"
        />
        <Button type="submit" size="icon-sm" disabled={!text.trim() || createMutation.isPending}>
          <Send className="h-3.5 w-3.5" />
        </Button>
      </form>
    </div>
  )
}

function PopupHistorySection({ orgId, recordId }: { orgId: string; recordId: string }) {
  const [expandedId, setExpandedId] = useState<string | null>(null)

  const { data, isLoading } = useQuery({
    queryKey: ['record-history', recordId],
    queryFn: () => auditApi.list(orgId, { resource_id: recordId, limit: 100 }),
    enabled: !!orgId && !!recordId,
  })

  const events = data?.items ?? []

  function eventLabel(type: string) {
    if (type.includes('CREATED')) return 'Record created'
    if (type.includes('UPDATED')) return 'Record updated'
    if (type.includes('DELETED')) return 'Record deleted'
    return type.replace(/_/g, ' ').toLowerCase()
  }

  function eventColor(type: string) {
    if (type.includes('CREATED')) return 'text-green-400 bg-green-500/10'
    if (type.includes('DELETED')) return 'text-destructive bg-destructive/10'
    return 'text-blue-400 bg-blue-500/10'
  }

  return (
    <div className="space-y-2 overflow-y-auto" style={{ minHeight: 300 }}>
      {isLoading && (
        <div className="space-y-2">
          {[1, 2, 3].map((i) => <div key={i} className="h-10 rounded bg-muted/40 animate-pulse" />)}
        </div>
      )}
      {!isLoading && events.length === 0 && (
        <div className="py-8 text-center text-muted-foreground">
          <History className="h-8 w-8 mx-auto mb-2 opacity-25" />
          <p className="text-sm">No history yet</p>
        </div>
      )}
      {events.map((ev: any) => {
        const expanded = expandedId === ev.id
        const before = ev.before_snapshot ?? ev.before
        const after = ev.after_snapshot ?? ev.after
        const hasDiff = !!before || !!after
        return (
          <div key={ev.id} className="rounded-md border border-border overflow-hidden">
            <button
              type="button"
              onClick={() => hasDiff && setExpandedId(expanded ? null : ev.id)}
              className={`w-full flex items-center gap-2.5 px-3 py-2 text-left ${hasDiff ? 'hover:bg-muted/30 cursor-pointer' : 'cursor-default'}`}
            >
              <span className={`text-[10px] font-semibold px-1.5 py-0.5 rounded uppercase ${eventColor(ev.event_type)}`}>
                {eventLabel(ev.event_type)}
              </span>
              <span className="flex-1 text-xs text-muted-foreground truncate">
                by {ev.actor_email ?? ev.actor_id ?? 'system'}
              </span>
              <span className="text-[10px] text-muted-foreground shrink-0">{timeAgo(ev.created_at)}</span>
              {hasDiff && (expanded
                ? <ChevronDown className="h-3 w-3 text-muted-foreground shrink-0" />
                : <ChevronRight className="h-3 w-3 text-muted-foreground shrink-0" />
              )}
            </button>
            {expanded && hasDiff && (
              <div className="border-t border-border grid grid-cols-2 divide-x divide-border text-[11px]">
                <div className="p-2">
                  <p className="text-muted-foreground mb-1 font-medium uppercase tracking-wide text-[10px]">Before</p>
                  <pre className="whitespace-pre-wrap text-foreground/70 leading-relaxed overflow-auto max-h-40">
                    {before ? JSON.stringify(before, null, 2) : '—'}
                  </pre>
                </div>
                <div className="p-2">
                  <p className="text-muted-foreground mb-1 font-medium uppercase tracking-wide text-[10px]">After</p>
                  <pre className="whitespace-pre-wrap text-foreground/70 leading-relaxed overflow-auto max-h-40">
                    {after ? JSON.stringify(after, null, 2) : '—'}
                  </pre>
                </div>
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}

// ── Main component ────────────────────────────────────────────────────────────

export function FormPopupModal({
  formId, tableId, recordId, orgId, appId, onClose, onSuccess, prefillByFieldName, currentValues,
}: {
  formId: string
  tableId: string
  recordId: string | null   // null = create mode
  orgId: string
  appId: string
  onClose: () => void
  // Receives the just-submitted values keyed by table column name, so a caller
  // (e.g. a data grid with a form→grid column mapping) can copy them onward.
  onSuccess: (savedByColumn?: Record<string, unknown>) => void
  prefillByFieldName?: Record<string, string>  // field name → value for create mode
  // "Current values" mode (PITAI-306): when set (keyed by column name), the
  // record's existing values are shown read-only at the TOP of the popup and
  // the input boxes start EMPTY — typing a value updates only that field on the
  // record (`recordId`); blank fields are left unchanged. Used when a grid's
  // linked-form column opens the matching record from another table.
  currentValues?: Record<string, unknown>
}) {
  const isCreate = !recordId
  const qc = useQueryClient()
  const [tab, setTab] = useState<PopupTab>('form')
  const [values, setValues] = useState<Record<string, string>>({})
  const [errors, setErrors] = useState<Record<string, string | undefined>>({})
  // What the form was seeded with. Only user edits count as unsaved work, so
  // the prefill and the async default-rule patch both write here too.
  const [baseline, setBaseline] = useState<Record<string, string>>({})
  const [initialized, setInitialized] = useState(false)
  const [selectedFormTabIdx, setSelectedFormTabIdx] = useState(0)

  const { data: form } = useQuery({
    queryKey: ['form', orgId, appId, formId],
    queryFn: () => formsApi.get(orgId, appId, formId),
    staleTime: 60_000,
  })

  const { data: formFields = [], isLoading: fieldsLoading } = useQuery({
    queryKey: ['form-fields', formId],
    queryFn: () => formsApi.listFields(orgId, appId, formId),
    staleTime: 60_000,
  })

  const { data: tableInfo, isLoading: tableLoading } = useQuery({
    queryKey: ['table', tableId],
    queryFn: () => tablesApi.get(orgId, tableId),
    staleTime: 60_000,

    // Link columns render like native user / lookup / relation columns.
    select: renderedTable,
  })

  const { data: record, isLoading: recordLoading } = useQuery({
    queryKey: ['record', tableId, recordId],
    queryFn: () => tablesApi.getRecord(orgId, tableId, recordId!),
    staleTime: 0,
    enabled: !isCreate,
  })

  const fieldById = useMemo(
    () => Object.fromEntries((tableInfo?.fields ?? []).map((f: Field) => [f.id, f])),
    [tableInfo],
  )

  const fieldByName = useMemo(
    () => Object.fromEntries((tableInfo?.fields ?? []).map((f: Field) => [f.name, f])),
    [tableInfo],
  )

  const token = useAuthStore((s) => s.token)
  const storeUser = useAuthStore((s) => s.user)
  const currentUserId = storeUser?.id ?? null

  // Fallback: share the ['me'] cache with AppShell — no extra network request.
  const { data: meUser } = useQuery({
    queryKey: ['me'],
    queryFn: () => import('@/api/auth').then((m) => m.authApi.me()),
    staleTime: 300_000,
    enabled: !!token && !currentUserId,
  })
  const currentUser = storeUser ?? meUser ?? null
  const resolvedUserId = currentUser?.id ?? null

  const { data: formDefaultRules = [], isFetched: defaultRulesFetched } = useQuery({
    queryKey: ['form-default-rules', formId],
    queryFn: () => rulesApi.getFormDefaultRules(formId),
    enabled: isCreate,
    staleTime: 30_000,
  })

  // Create-mode defaults for the given current values (keyed by field id).
  const defaultsFor = (current: Record<string, string>): Record<string, string> => {
    if (!tableInfo) return {}
    const onForm = new Set(formFields.map((f: FormField) => f.field_id))
    return computeCreateDefaults({
      entries: formDefaultRules,
      fields: tableInfo.fields ?? [],
      keyFor: (f) => (onForm.has(f.id) ? f.id : null),
      values: current,
      currentUser,
    })
  }

  useEffect(() => {
    if (initialized) return
    if (!formFields.length || !tableInfo) return
    // "Current values" mode shows the record at the top and keeps the boxes
    // empty — don't wait for the record fetch or prefill anything.
    if (currentValues) { setValues({}); setBaseline({}); setInitialized(true); return }
    if (!isCreate && !record) return
    // In create mode, wait for the default rules fetch before initializing
    // so they can be applied in the first pass (avoids a double-render where
    // the form opens empty then suddenly fills in).
    if (isCreate && !defaultRulesFetched) return

    const prefill: Record<string, string> = {}

    if (!isCreate && record) {
      formFields.forEach((ff: FormField) => {
        const tableField = fieldById[ff.field_id]
        if (tableField && record[tableField.name] != null) {
          prefill[ff.field_id] = String(record[tableField.name])
        }
      })
    }

    if (prefillByFieldName) {
      Object.entries(prefillByFieldName).forEach(([name, val]) => {
        const field = fieldByName[name]
        if (field) prefill[field.id] = val
      })
    }

    // Apply create defaults (rule defaults, field defaults, name/email of a
    // defaulted user column). A separate effect below re-applies once the
    // user object arrives from /users/me.
    if (isCreate) Object.assign(prefill, defaultsFor(prefill))

    setValues(prefill)
    setBaseline(prefill)
    setInitialized(true)
  }, [record, formFields, tableInfo, fieldById, fieldByName, initialized, isCreate, prefillByFieldName, currentValues, formDefaultRules, defaultRulesFetched])
  // ^ intentionally omits resolvedUserId — the effect below patches it in once the user arrives

  // Once the current user becomes available (async /users/me fetch), re-apply
  // any default rule entries that still resolve to empty because the user id
  // wasn't known yet during initialization.
  useEffect(() => {
    if (!isCreate || !initialized || !resolvedUserId || !formDefaultRules.length || !tableInfo) return
    // Only fills fields that are still empty (never overwrites user input).
    setValues((prev) => {
      const patch = defaultsFor(prev)
      return Object.keys(patch).length ? { ...prev, ...patch } : prev
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resolvedUserId, initialized, isCreate, formDefaultRules, formFields, tableInfo])

  // ── Step / field derivation ──────────────────────────────────────────────

  const sortedFields = useMemo(
    () => [...formFields].sort((a: FormField, b: FormField) => a.display_order - b.display_order),
    [formFields],
  )

  // Tabs are persisted in the legacy `steps_config` column (renamed in UI).
  const formTabs: FormTab[] = (form?.steps_config as FormTab[] | null | undefined) ?? []
  const hasFormTabs = formTabs.length > 0
  const effectiveTabIdx = hasFormTabs && selectedFormTabIdx >= formTabs.length ? 0 : selectedFormTabIdx

  const tabFields = hasFormTabs
    ? sortedFields.filter((ff: FormField) => (ff.step_number ?? 0) === effectiveTabIdx)
    : sortedFields

  const visibleTabFields = tabFields.filter((ff: FormField) => isVisible(ff, values))

  // Per-field unsaved check — drives the warning rail on each changed field,
  // the same vocabulary the DataGrid uses for a pending cell.
  // Only in edit mode: the marker means "differs from what's stored", and in
  // create mode nothing is stored yet, so every filled field would carry one.
  const isFieldDirty = (fieldId: string) =>
    !isCreate && (values[fieldId] ?? '') !== (baseline[fieldId] ?? '')
  const valuesDirty = [...new Set([...Object.keys(values), ...Object.keys(baseline)])]
    .some((k) => (values[k] ?? '') !== (baseline[k] ?? ''))

  const { registerField, focusField } = useFieldAnchors()

  // "3 of 8 required", counted across the whole form rather than the open tab:
  // the number answers "can I submit yet", which depends on tabs the user
  // isn't looking at. Skipped entirely in current-values mode, where a blank
  // box means "keep the existing value" and nothing is really required.
  const requiredStats = (() => {
    let filled = 0
    let total = 0
    if (currentValues) return { filled, total }
    for (const ff of sortedFields) {
      if (!isVisible(ff, values)) continue
      const tf = fieldById[ff.field_id]
      if (!(ff.is_required || tf?.is_required)) continue
      total++
      const v = values[ff.field_id]
      if (v != null && String(v).trim() !== '') filled++
    }
    return { filled, total }
  })()

  /** Errors attached to an actual field. `_form` is a whole-form message and
   *  has nowhere to jump to, so it must not be counted or targeted. */
  const fieldErrorIds = Object.keys(errors).filter((k) => k !== '_form' && errors[k])

  /** First error in display order, not object-key order — "first" has to mean
   *  what the user sees or the jump lands somewhere arbitrary. */
  const firstErrorFieldId = (): string | undefined =>
    sortedFields.find((ff: FormField) => fieldErrorIds.includes(ff.field_id))?.field_id

  /** Take the user to a field: switch to its tab first, then scroll and focus.
   *  Deferred because a tab switch remounts the field, so its anchor doesn't
   *  exist until after that render. */
  const goToField = (fieldId: string) => {
    const ff = sortedFields.find((f: FormField) => f.field_id === fieldId)
    if (hasFormTabs && ff) setSelectedFormTabIdx(ff.step_number ?? 0)
    window.setTimeout(() => focusField(fieldId), 0)
  }

  // ── DataGrid attachments (master-detail) ─────────────────────────────────
  // A record form opened through a grid's linked_form_id must show the same
  // child grids FormEntryPage and the form widget show — otherwise the child
  // tabs silently vanish depending on how the user got here.
  const attachments: DataGridAttachment[] = (form?.data_grid_attachments as DataGridAttachment[] | undefined) ?? []
  // Relationships + tables resolve an attachment to its fk column / label.
  // Only fetched when there is something to resolve.
  const { data: designerLayout } = useQuery({
    queryKey: ['designer-layout', orgId, appId],
    queryFn: () => designerApi.getLayout(orgId, appId),
    enabled: !!orgId && !!appId && attachments.length > 0,
    staleTime: 60_000,
  })
  const allRelationships: TableRelationship[] = (designerLayout as { relationships?: TableRelationship[] } | undefined)?.relationships ?? []
  const { data: allTables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId, appId),
    enabled: !!orgId && !!appId && attachments.length > 0,
    staleTime: 60_000,
  })
  const tabAttachments = hasFormTabs
    ? attachments.filter((a) => (a.tab_index ?? null) === effectiveTabIdx)
    : attachments

  /** Resolve an attachment to the child table and FK column its rows need.
   *  Child is whichever side of the relationship isn't this form's table. */
  const resolveChild = (attachment: DataGridAttachment) => {
    const rel = allRelationships.find((r) => r.id === attachment.relationship_id)
    if (!rel || !rel.fk_column_name) return null
    const childTableId = rel.from_table_id === tableId ? rel.to_table_id : rel.from_table_id
    return { rel, childTableId, fkColumn: rel.fk_column_name }
  }

  // Child rows entered before the parent exists — buffered here, POSTed once
  // the parent save returns an id. See stagedChildren.ts.
  const { stagedChildren, setRowsFor, stagedCount, clearStaged, commitStagedChildren } = useStagedChildren()
  // Rows whose first save failed, handed back to the grid as staged rows.
  const [failedChildRows, setFailedChildRows] = useState<Record<string, Record<string, unknown>[]>>({})
  // Bumped with the above to remount the grids — `initialStagedRows` seeds
  // once per mount by design.
  const [childRetryKey, setChildRetryKey] = useState(0)
  // Partial-failure notice: the parent saved, some of its children didn't.
  const [childSaveError, setChildSaveError] = useState<string | null>(null)
  // The record id the parent save produced, so the child grids can switch to
  // normal parent-scoped mode for the retry without the modal closing.
  const [savedParentId, setSavedParentId] = useState<string | null>(null)
  const effectiveRecordId = recordId ?? savedParentId

  // Child rows entered before the parent exists are unsaved work too —
  // closing the modal would drop them silently.
  useUnsavedGuard(valuesDirty || stagedCount > 0)

  // ── Voice fill ──────────────────────────────────────────────────────────────
  const fillableVoiceFields: VoiceFieldMeta[] = visibleTabFields
    .filter((ff: FormField) => {
      if (ff.is_readonly) return false
      const tf = fieldById[ff.field_id]
      if (!tf || tf.is_readonly || tf.is_system || tf.is_primary_key) return false
      return FILLABLE_VOICE_TYPES.has(ff.field_type_override ?? tf.field_type)
    })
    .map((ff: FormField) => {
      const tf = fieldById[ff.field_id]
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
    appId,
    fields: fillableVoiceFields,
    onApplyPatch: (patch) => {
      setValues((prev) => ({ ...prev, ...patch }))
      setErrors((prev) => {
        const e = { ...prev }
        for (const k of Object.keys(patch)) e[k] = undefined
        return e
      })
    },
  })
  const showVoice = voiceSupported && (typeof navigator === 'undefined' || navigator.onLine)

  // ── Validation ────────────────────────────────────────────────────────────

  // Returns the error map rather than a boolean: the caller needs to know
  // *which* field failed to route the user there, and reading `errors` back
  // out of state in the same tick would see the pre-setState value.
  function validateFields(fields: FormField[]): Record<string, string> {
    const newErrors: Record<string, string> = {}
    for (const ff of fields) {
      if (!isVisible(ff, values)) continue
      const val = values[ff.field_id] ?? ''
      // Current-values mode: blank box = "keep existing", so skip validation
      // (incl. required) for fields the user didn't touch.
      if (currentValues && val.trim() === '') continue
      const tableField = fieldById[ff.field_id]
      const err = validateField(ff, val, tableField)
      if (err) newErrors[ff.field_id] = err
    }
    setErrors(newErrors)
    return newErrors
  }

  // ── Submit ────────────────────────────────────────────────────────────────

  const submitMutation = useMutation({
    mutationFn: () => {
      const allVisible = sortedFields.filter((ff: FormField) => isVisible(ff, values))
      const data: Record<string, unknown> = {}
      allVisible.forEach((ff: FormField) => {
        const v = values[ff.field_id]
        // Current-values mode: only submit fields the user actually filled, so
        // an UPDATE touches just the changed columns.
        if (currentValues) {
          if (v !== undefined && String(v).trim() !== '') data[ff.field_id] = v
        } else if (v !== undefined) {
          data[ff.field_id] = v
        }
      })
      // `effectiveRecordId`, not `recordId`: after a partial child failure the
      // parent already exists, so re-submitting must update it rather than
      // create a second copy.
      return formsApi.submit(orgId, appId, formId, data, {}, effectiveRecordId ?? undefined, isCreate && !savedParentId ? prefillByFieldName : undefined)
    },
    onSuccess: async (result: unknown) => {
      if (recordId) qc.invalidateQueries({ queryKey: ['record', tableId, recordId] })
      setChildSaveError(null)
      const newId = (result as { id?: string } | null)?.id
      const parentId = effectiveRecordId ?? newId

      // Staged child rows go in only after the parent exists — they need its
      // id for their FK. The parent is already committed here, so a child
      // failure can't be rolled back: those rows come back as staged rows on
      // an edit-mode grid, with the modal held open so nothing is lost.
      if (stagedCount > 0 && parentId) {
        const plans: ChildCommitPlan[] = []
        for (const a of attachments) {
          if (!stagedChildren[a.id]?.length) continue
          const child = resolveChild(a)
          if (child) plans.push({ attachmentId: a.id, childTableId: child.childTableId, fkColumn: child.fkColumn })
        }
        const res = await commitStagedChildren(qc, orgId, parentId, plans)
        clearStaged()
        setFailedChildRows(res.failedRows)
        // Remount the grids either way — the rows they still hold staged have
        // just been POSTed, so a grid that kept them would show phantom "new"
        // rows. The remount re-seeds only what actually failed.
        setChildRetryKey((n) => n + 1)
        if (res.failed > 0) {
          setSavedParentId(parentId)
          setChildSaveError(partialChildFailureMessage(res))
          return
        }
      }

      // Surface the submitted values keyed by column name (field_id → name via
      // tableInfo) so a form→grid mapping can copy them into the grid row.
      const savedByColumn: Record<string, unknown> = {}
      sortedFields.forEach((ff: FormField) => {
        const col = fieldById[ff.field_id]?.name
        if (col && values[ff.field_id] !== undefined) savedByColumn[col] = values[ff.field_id]
      })
      onSuccess(savedByColumn)
    },
    onError: (err: unknown) => {
      const e = err as { message?: string; fieldErrors?: Record<string, string>; response?: { data?: { detail?: string } } }
      const fieldErrors = e.fieldErrors ?? {}
      if (Object.keys(fieldErrors).length > 0) {
        // Map backend field_name (column name) → FormField field_id
        const tableFields = tableInfo?.fields ?? []
        const mapped: Record<string, string> = {}
        for (const [fieldName, msg] of Object.entries(fieldErrors)) {
          const tableField = tableFields.find((f: { id: string; name: string }) => f.name === fieldName)
          const ff = tableField
            ? sortedFields.find((f: FormField) => f.field_id === tableField.id)
            : null
          mapped[ff ? ff.field_id : fieldName] = msg
        }
        setErrors(mapped)
      } else {
        const msg = e.message ?? e.response?.data?.detail ?? 'Failed to save.'
        setErrors({ _form: msg })
      }
    },
  })

  const handleSubmit = () => {
    const allVisible = sortedFields.filter((ff: FormField) => isVisible(ff, values))
    const newErrors = validateFields(allVisible)
    if (Object.keys(newErrors).length === 0) {
      submitMutation.mutate()
      return
    }
    // Take the user to what failed — switching tabs if it's on another one,
    // then scrolling it into view and focusing it.
    const firstErrId = sortedFields.find((ff: FormField) => newErrors[ff.field_id])?.field_id
    if (firstErrId) goToField(firstErrId)
  }

  const isLoading = fieldsLoading || tableLoading || (!isCreate && recordLoading)

  // In create mode, hide Comments and History tabs
  const TABS: { id: PopupTab; label: string; icon: React.ElementType }[] = isCreate
    ? [{ id: 'form', label: 'Form', icon: AlignLeft }]
    : [
        { id: 'form', label: 'Form', icon: AlignLeft },
        { id: 'comments', label: 'Comments', icon: MessageSquare },
        { id: 'history', label: 'History', icon: History },
      ]

  return (
    <Modal open onClose={onClose} title={isCreate ? 'Add Record' : 'Edit Record'} size="lg">
      <div className="flex border-b border-border mb-4 -mt-1">
        {TABS.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            type="button"
            onClick={() => setTab(id)}
            className={`flex items-center gap-1.5 px-4 py-2 text-sm font-medium border-b-2 transition-colors ${
              tab === id
                ? 'border-primary text-primary'
                : 'border-transparent text-muted-foreground hover:text-foreground'
            }`}
          >
            <Icon className="h-3.5 w-3.5" />
            {label}
          </button>
        ))}
      </div>

      {tab === 'form' && (
        isLoading ? (
          <div className="flex items-center justify-center py-12 text-sm text-muted-foreground">Loading…</div>
        ) : (
          // Ctrl/Cmd+Enter and Ctrl/Cmd+S submit. A synthetic handler, not a
          // native listener: an embedded child grid claims Ctrl+S for its own
          // pending rows, and only another synthetic handler honours the
          // stopPropagation it does that with.
          <div
            className={hasFormTabs ? 'grid gap-4 grid-cols-[180px_1fr]' : 'space-y-4'}
            onKeyDown={submitHotkeyHandler(handleSubmit)}
          >
            {/* Tabs sidebar — only when the form defines tabs */}
            {hasFormTabs && (
              <nav className="flex flex-col gap-1 self-start">
                {formTabs.map((t, idx) => {
                  const isActive = effectiveTabIdx === idx
                  const hasError = sortedFields.some(
                    (ff: FormField) => (ff.step_number ?? 0) === idx && errors[ff.field_id],
                  )
                  return (
                    <button
                      key={t.id}
                      type="button"
                      onClick={() => setSelectedFormTabIdx(idx)}
                      className={`group flex items-center justify-between gap-2 rounded-md px-3 py-2 text-left text-xs transition-colors border ${
                        isActive
                          ? 'border-primary/40 bg-primary/10 text-primary'
                          : 'border-transparent text-foreground hover:bg-muted/40'
                      }`}
                    >
                      {/* Label only — the per-tab field count that used to sit
                          on the right is authoring information. This popup
                          opens in the published portal too. See the same
                          removal in FormEntryPage / DashboardViewPage. */}
                      <span className="flex items-center gap-1.5 truncate">
                        <Layers className={`h-3 w-3 shrink-0 ${isActive ? 'text-primary' : 'text-muted-foreground/60'}`} />
                        <span className="truncate font-medium">{t.label}</span>
                        {hasError && <span className="h-1.5 w-1.5 rounded-full bg-destructive shrink-0" title="Has errors" />}
                      </span>
                    </button>
                  )
                })}
              </nav>
            )}

            {/* Form content */}
            <div className="space-y-4 min-w-0">
              {hasFormTabs && (
                <h3 className="text-sm font-semibold text-foreground">{formTabs[effectiveTabIdx]?.label ?? ''}</h3>
              )}

              {/* Current values (PITAI-306) — the matched record's existing
                  values, shown read-only at the top. The boxes below stay empty;
                  fill one to change that field. */}
              {currentValues && (
                <div className="rounded-md border border-border bg-surface/50 p-3 space-y-1.5">
                  <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">
                    Current values
                  </p>
                  <div className="grid grid-cols-2 gap-x-4 gap-y-1">
                    {sortedFields.map((ff: FormField) => {
                      const col = fieldById[ff.field_id]?.name
                      const cur = col ? currentValues[col] : undefined
                      return (
                        <div key={ff.id} className="flex items-baseline gap-1.5 text-xs min-w-0">
                          <span className="text-muted-foreground shrink-0">{ff.label || fieldById[ff.field_id]?.label || col}:</span>
                          <span className="text-foreground font-medium truncate">
                            {cur == null || cur === '' ? '—' : String(cur)}
                          </span>
                        </div>
                      )
                    })}
                  </div>
                  <p className="text-[11px] text-muted-foreground/70 pt-1">
                    Fill a field below to change it; leave blank to keep the current value.
                  </p>
                </div>
              )}

              {/* Builder's 4-column layout on desktop, collapsing to two and
                  then one as the modal narrows. */}
              <div className={FORM_GRID_CLASS}>
                {visibleTabFields.map((ff: FormField) => {
                  const tableField = fieldById[ff.field_id]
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
                          if (errors[ff.field_id]) setErrors((prev) => ({ ...prev, [ff.field_id]: undefined }))
                        }}
                        error={errors[ff.field_id]}
                        orgId={orgId}
                        fieldIdByName={(n) => fieldByName[n]?.id}
                        onApplyMap={(patch) => {
                          // Lookup pick → auto-fill the mapped target fields.
                          setValues((prev) => ({ ...prev, ...patch }))
                          setErrors((prev) => {
                            const e = { ...prev }
                            for (const k of Object.keys(patch)) e[k] = undefined
                            return e
                          })
                        }}
                      />
                    </div>
                  )
                })}
                {hasFormTabs && visibleTabFields.length === 0 && (
                  <p className={cn(fieldColClass(4), 'text-sm text-muted-foreground italic')}>No fields on this tab.</p>
                )}
              </div>

              {/* Embedded child grids for this tab. In edit mode each is
                  scoped to the record being edited; in create mode there is no
                  parent id yet, so the grid stages its rows and the submit
                  above POSTs them once it has one. */}
              {tabAttachments.length > 0 && <hr className="border-border my-2" />}
              {tabAttachments.map((attachment) => {
                const child = resolveChild(attachment)
                if (!child) return null
                const childTable = allTables.find((t) => t.id === child.childTableId)
                const label = attachment.label || childTable?.name || 'Related records'
                const retry = failedChildRows[attachment.id]
                return (
                  <ChildGridSection
                    // Remounting is what re-seeds the retry rows.
                    key={`${attachment.id}:${childRetryKey}`}
                    attachmentId={attachment.id}
                    label={label}
                    orgId={orgId}
                    appId={appId}
                    gridId={attachment.data_grid_id}
                    parentRecordId={effectiveRecordId ?? undefined}
                    parentFkColumn={child.fkColumn}
                    deferCreate={!effectiveRecordId}
                    onStagedRowsChange={!effectiveRecordId ? setRowsFor(attachment.id) : undefined}
                    initialStagedRows={retry}
                    errorNote={retry?.length ? `${retry.length} row${retry.length === 1 ? '' : 's'} not saved` : null}
                  />
                )
              })}

              {errors._form && <p className="text-sm text-destructive">{errors._form}</p>}
              {childSaveError && <p className="text-sm text-destructive">{childSaveError}</p>}

              <div className="flex items-center justify-between gap-2 pt-2 border-t border-border">
                <div className="flex items-center gap-2 min-w-0">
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
                  {voiceError && (
                    <span className="text-xs text-destructive truncate" title={voiceError}>{voiceError}</span>
                  )}
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  {/* Status next to the button the user is about to press. */}
                  <ErrorSummaryChip
                    count={fieldErrorIds.length}
                    onJump={() => {
                      const first = firstErrorFieldId()
                      if (first) goToField(first)
                    }}
                  />
                  {fieldErrorIds.length === 0 && <RequiredCounter filled={requiredStats.filled} total={requiredStats.total} />}
                  <Button variant="outline" size="sm" onClick={onClose}>Cancel</Button>
                  <Button size="sm" onClick={handleSubmit} isLoading={submitMutation.isPending}>
                    {isCreate && !savedParentId ? 'Add Record' : 'Save Changes'}
                  </Button>
                </div>
              </div>
            </div>
          </div>
        )
      )}

      {tab === 'comments' && recordId && (
        <PopupCommentsSection tableId={tableId} recordId={recordId} />
      )}

      {tab === 'history' && recordId && (
        <PopupHistorySection orgId={orgId} recordId={recordId} />
      )}
    </Modal>
  )
}
