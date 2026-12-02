import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { AlertCircle, AlertTriangle, BookOpen, FileJson, Table2, FileText, BarChart2, Zap, PlugZap, List, Database, Grid3x3, ShieldCheck, Bot, Wrench, Server, Layers, Rows3, Paperclip, Plus, RefreshCw } from 'lucide-react'
import { appsApi, type ImportIssue, type ImportPlan, type RecordMode } from '@/api/apps'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/modal'
import { Input } from '@/components/ui/input'
import { formatBytes, readBundleManifest } from '@/lib/zipManifest'
import type { App } from '@/types'

/** Bundle versions this build can import. 1.0 is the legacy bare-JSON bundle
 *  (records inline under `tables[i].records`); 1.1 is the zip container; 2.0
 *  carries no schema at all — it names the tables it references and binds to
 *  the ones the target org already has. The two older formats still import:
 *  their tables are split out and landed as a data model first. */
const SUPPORTED_VERSIONS = ['1.0', '1.1', '2.0']

/** Parsed shape we expect from a Pike export bundle's manifest. Loose-typed by
 *  design — bundles from older versions omit whole sections, so we read each
 *  list as optional and default to empty. */
export interface ParsedBundle extends Record<string, unknown> {
  pike_export_version?: string
  exported_at?: string
  /** The source APP's published version — what the target will land on.
   *  Null/absent when the source was never published, or on a v1.0 bundle. */
  app_version?: { version_number?: number; release_notes?: string | null } | null
  app?: {
    name?: string
    description?: string | null
    // Schema the bundle was exported FROM. Informational only — the import
    // always writes into the destination org's schema.
    db_schema?: string | null
  }
  /**
   * v2.0: the tables and fields this app's own artifacts reference, by name —
   * not the tables themselves. Every one of them has to resolve in the target
   * org or the import is refused, which is what `plan.data_model` checks.
   */
  data_model?: {
    version_number?: number | null
    fingerprint?: string | null
    tables?: Array<{ name?: string; fields?: unknown[] }>
  }
  /** Totals computed at export time, so the browser never has to count what it
   *  deliberately did not read. No `records` since 2.0 — rows travel with the
   *  data model. */
  counts?: {
    tables?: number
    records?: number
    attachments?: number
    attachment_bytes?: number
    knowledge_bases?: number
    kb_documents?: number
    kb_chunks?: number
  }
  /** `include_records` is 1.x only — a 2.0 export has no such choice to make. */
  export_options?: {
    include_records?: boolean
    include_attachments?: boolean
    include_kb_embeddings?: boolean
  }
  /** Knowledge bases and their documents. The documents' text and vectors are
   *  not in the manifest — they are separate entries in the zip — so only the
   *  metadata is readable here. Absent on a bundle written before KBs
   *  travelled. */
  knowledge_bases?: Array<{ name?: string; purpose?: string | null; documents?: unknown[] }>
  /** 1.x only — the schema the bundle used to carry. */
  tables?: unknown[]
  attachments?: unknown[]
  forms?: unknown[]
  reports?: unknown[]
  dashboards?: unknown[]
  sections?: unknown[]
  workflows?: unknown[]
  lookups?: unknown[]
  views?: unknown[]
  data_grids?: unknown[]
  rules?: unknown[]
  agents?: unknown[]
  tools?: unknown[]
  mcp_servers?: unknown[]
}

/** How many records a bundle carries, which since 2.0 is always none: rows
 *  belong to the data model. A 1.x bundle still has them — v1.1 states the
 *  total in `counts`, v1.0 has the rows inline and has to be counted. */
function bundleRecordCount(bundle: ParsedBundle): number {
  if (typeof bundle.counts?.records === 'number') return bundle.counts.records
  // `tables` is `unknown[]`, so the accumulator needs the annotation — without
  // it `sum` infers as `unknown` and the whole build fails to typecheck.
  return (bundle.tables ?? []).reduce<number>(
    (sum, t) => sum + ((t as { records?: unknown[] }).records?.length ?? 0),
    0,
  )
}

/** Does this bundle predate the split, and so carry its own schema and rows? */
function isLegacyBundle(bundle: ParsedBundle): boolean {
  return bundle.pike_export_version === '1.0' || bundle.pike_export_version === '1.1'
}

/** Tables the bundle involves: NAMED in 2.0, carried in 1.x. */
function bundleTableCount(bundle: ParsedBundle): number {
  return (
    bundle.data_model?.tables?.length ??
    bundle.counts?.tables ??
    (bundle.tables ?? []).length
  )
}

/** Triggers ride inside `workflows[].triggers[]`; bundles exported before they
 *  travelled have no key, which counts as zero. */
function bundleTriggerCount(bundle: ParsedBundle): number {
  return (bundle.workflows ?? []).reduce<number>(
    (sum, w) => sum + ((w as { triggers?: unknown[] }).triggers?.length ?? 0),
    0,
  )
}

/** The per-entity counts shown in both the Import and Export previews, so the
 *  two screens always list the same set of entity types. */
export function bundleCountItems(bundle: ParsedBundle): Array<{ icon: typeof Table2; label: string; value: number }> {
  const legacy = isLegacyBundle(bundle)
  return [
    // "Referenced" rather than "Tables" for a 2.0 bundle, because the number
    // means something different: not what the file contains, but what the
    // target org has to already have.
    { icon: Table2, label: legacy ? 'Tables' : 'Tables used', value: bundleTableCount(bundle) },
    // Only a 1.x bundle has rows in it at all; listing "Records: 0" for a 2.0
    // one would read as data loss rather than as a different shipping route.
    ...(legacy ? [{ icon: Rows3, label: 'Records', value: bundleRecordCount(bundle) }] : []),
    { icon: FileText, label: 'Forms', value: (bundle.forms ?? []).length },
    { icon: BarChart2, label: 'Reports', value: (bundle.reports ?? []).length },
    { icon: FileJson, label: 'Pages', value: (bundle.dashboards ?? []).length },
    { icon: Layers, label: 'Sections', value: (bundle.sections ?? []).length },
    { icon: Zap, label: 'Workflows', value: (bundle.workflows ?? []).length },
    { icon: PlugZap, label: 'Triggers', value: bundleTriggerCount(bundle) },
    { icon: List, label: 'Lookups', value: (bundle.lookups ?? []).length },
    { icon: Database, label: 'Views', value: (bundle.views ?? []).length },
    { icon: Grid3x3, label: 'Data grids', value: (bundle.data_grids ?? []).length },
    { icon: ShieldCheck, label: 'Rules', value: (bundle.rules ?? []).length },
    { icon: Bot, label: 'Agents', value: (bundle.agents ?? []).length },
    { icon: BookOpen, label: 'Knowledge bases', value: (bundle.knowledge_bases ?? []).length },
    { icon: Wrench, label: 'Tools', value: (bundle.tools ?? []).length },
    { icon: Server, label: 'MCP servers', value: (bundle.mcp_servers ?? []).length },
  ]
}

/** Strip trailing ` (imported)` markers from a source app name so the
 *  default for the App Name field doesn't accumulate suffixes on re-imports.
 *  Mirrors the backend `_strip_imported_suffix` in export_import_service.py. */
function stripImportedSuffix(name: string): string {
  let s = (name || '').trim()
  for (;;) {
    const next = s.replace(/\s*\(imported\)\s*$/i, '').trim()
    if (next === s) return s
    s = next
  }
}

interface ImportAppModalProps {
  orgId: string
  file: File | null
  onClose: () => void
  onSuccess: (app: App) => void
}

export function ImportAppModal({ orgId, file, onClose, onSuccess }: ImportAppModalProps) {
  const [bundle, setBundle] = useState<ParsedBundle | null>(null)
  const [parseError, setParseError] = useState<string | null>(null)
  const [appName, setAppName] = useState('')
  const [fieldErrors, setFieldErrors] = useState<{ app_name?: string }>({})
  const [formError, setFormError] = useState<string | null>(null)
  // Auto-detected existing app this bundle matches (so we can offer Update vs
  // Create new), and the chosen mode.
  const [match, setMatch] = useState<{ id: string; name: string } | null>(null)
  const [mode, setMode] = useState<'create' | 'update'>('create')
  const [recordMode, setRecordMode] = useState<RecordMode>('merge')
  // Replace deletes rows. It takes a second, deliberate acknowledgement.
  const [replaceConfirmed, setReplaceConfirmed] = useState(false)
  // The diff is tagged with the target and policy it was computed for, so a
  // result that arrives after the user changed either is simply not rendered.
  const [planFor, setPlanFor] = useState<{ key: string; data: ImportPlan } | null>(null)
  const [planning, setPlanning] = useState(false)
  // Set once the import returns with things it could not carry across, so the
  // user sees them before we navigate into the new app.
  const [result, setResult] = useState<{ app: App; issues: ImportIssue[] } | null>(null)
  // Whether the "an app by this name already exists" switch has fired for this
  // file. A ref, not state: it must not re-trigger a render or a re-plan.
  const autoMatched = useRef(false)

  // Read the manifest the first time the modal opens with a fresh file. Reset
  // state when the file slot is cleared (modal closing).
  useEffect(() => {
    if (!file) {
      setBundle(null)
      setParseError(null)
      setAppName('')
      setFieldErrors({})
      setFormError(null)
      setMatch(null)
      setMode('create')
      setRecordMode('merge')
      setReplaceConfirmed(false)
      setPlanFor(null)
      setResult(null)
      autoMatched.current = false
      return
    }
    let cancelled = false
    // Only the manifest is read here — for a zip the browser slices the first
    // entry out of the file head; records and attachments are never loaded.
    readBundleManifest(file)
      .then((parsed) => {
        if (cancelled) return
        const manifest = parsed as ParsedBundle
        const version = manifest.pike_export_version
        if (!version || !SUPPORTED_VERSIONS.includes(version)) {
          setParseError(
            version
              ? `This bundle is version ${version}, which this version of Pike cannot import.`
              : 'This file is not a Pike export bundle (no version marker).',
          )
          return
        }
        setBundle(manifest)
        const cleanBase = stripImportedSuffix(manifest.app?.name ?? '')
        setAppName(cleanBase ? `${cleanBase} (imported)` : '')
      })
      .catch((e: Error) => { if (!cancelled) setParseError(e.message) })
    return () => { cancelled = true }
  }, [file, orgId])

  // The plan is fetched in BOTH modes now, not just update. Since 2.0 the one
  // thing that can refuse a create is whether this org already holds the
  // tables the bundle names, and that is the answer most expensive to discover
  // after the fact.
  const planKey = mode === 'update' && match ? `update:${match.id}:${recordMode}` : 'create::'
  useEffect(() => {
    if (!bundle) return
    const [kind, targetAppId, wanted] = planKey.split(':')
    let cancelled = false
    setPlanning(true)
    appsApi
      .importPlan(orgId, bundle, kind === 'update'
        ? { targetAppId, recordMode: wanted as RecordMode }
        : undefined)
      .then((res) => {
        if (cancelled) return
        setPlanFor({ key: planKey, data: res })
        // Does this bundle match an existing app? If so, default to Update —
        // once only, so a user who deliberately switches back to Create new is
        // not yanked forward again by the next plan that comes back.
        if (res.match && !autoMatched.current) {
          autoMatched.current = true
          setMatch(res.match)
          setMode('update')
        }
      })
      .catch(() => { /* the plan is advisory; the import itself still validates */ })
      .finally(() => { if (!cancelled) setPlanning(false) })
    return () => { cancelled = true }
  }, [bundle, planKey, orgId])

  const importMutation = useMutation({
    mutationFn: () =>
      appsApi.importApp(orgId, file!, mode === 'update' && match
        ? { mode: 'update', target_app_id: match.id, record_mode: recordMode }
        : { app_name: appName.trim() || undefined }),
    onSuccess: (res) => {
      const issues = res.issues ?? []
      // Clean imports go straight through; anything lost gets read first.
      if (issues.length === 0) onSuccess(res as unknown as App)
      else setResult({ app: res as unknown as App, issues })
    },
    onError: (err: unknown) => {
      // PikeException → { error: { code, message } }; HTTPException → { detail }
      const e = err as { response?: { data?: { error?: { code?: string; message?: string }; detail?: string } } }
      const code = e?.response?.data?.error?.code
      const message = e?.response?.data?.error?.message ?? e?.response?.data?.detail ?? 'Import failed.'
      const next: { app_name?: string } = {}
      if (code === 'APP_NAME_DUPLICATE') {
        next.app_name = message
      } else {
        setFormError(message)
      }
      setFieldErrors(next)
    },
  })

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    setFormError(null)
    setFieldErrors({})
    if (mode === 'create' && !appName.trim()) {
      setFieldErrors({ app_name: 'App name is required.' })
      return
    }
    importMutation.mutate()
  }

  const counts = useMemo(() => (bundle ? bundleCountItems(bundle) : []), [bundle])
  const plan = planFor?.key === planKey ? planFor.data : null
  const legacy = bundle ? isLegacyBundle(bundle) : false
  const attachmentCount = bundle?.counts?.attachments ?? 0
  const attachmentBytes = bundle?.counts?.attachment_bytes ?? 0
  // Replace only means anything for a 1.x bundle, which still carries its rows.
  // On a 2.0 bundle the backend refuses it rather than reading it as "empty
  // every table", so don't let it be chosen here either.
  const replaceBlocked = mode === 'update' && recordMode === 'replace' && !!plan?.records?.blocked
  // The target is already at or past the bundle's app version. The backend
  // refuses this with a 409 before it writes anything; say so here rather than
  // let an admin confirm a destructive sync that is never going to run.
  const versionBlocked = mode === 'update' && !!plan?.app_version?.blocked
  // The hard gate since 2.0, and it applies in both modes: this org does not
  // hold a table the app references, so there is nothing for it to bind to.
  const modelBlocked = !!plan?.data_model?.blocked
  const blocked =
    modelBlocked ||
    versionBlocked ||
    replaceBlocked ||
    (mode === 'update' && recordMode === 'replace' && !replaceConfirmed)

  if (result) {
    return (
      <Modal open onClose={() => onSuccess(result.app)} title="Imported with warnings" size="md">
        <ImportIssues issues={result.issues} appName={result.app.name} />
        <div className="flex justify-end gap-2 pt-4">
          <Button type="button" onClick={() => onSuccess(result.app)}>Open App</Button>
        </div>
      </Modal>
    )
  }

  return (
    <Modal open={!!file} onClose={onClose} title="Import App" size="md">
      {parseError ? (
        <div className="space-y-4">
          <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
            <AlertCircle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
            <p className="text-sm text-destructive">{parseError}</p>
          </div>
          <div className="flex justify-end">
            <Button variant="outline" onClick={onClose}>Close</Button>
          </div>
        </div>
      ) : bundle ? (
        <form onSubmit={submit} className="space-y-4">
          <DataModelRequirement plan={plan} />

          {match && (
            <div className="rounded-md border border-border bg-surface/50 p-3 space-y-2">
              <p className="text-sm text-foreground">
                An app named <span className="font-medium">“{match.name}”</span> already exists in this organization.
              </p>
              <label className="flex items-start gap-2 text-sm cursor-pointer">
                <input type="radio" className="mt-1 accent-primary" checked={mode === 'update'} onChange={() => setMode('update')} />
                <span><span className="text-foreground font-medium">Update the existing app</span> — overwrite it to match this bundle.</span>
              </label>
              <label className="flex items-start gap-2 text-sm cursor-pointer">
                <input type="radio" className="mt-1 accent-primary" checked={mode === 'create'} onChange={() => setMode('create')} />
                <span><span className="text-foreground font-medium">Create a new app</span> — import as a separate copy.</span>
              </label>
            </div>
          )}

          {mode === 'update' && match && (
            <>
              {versionBlocked && (
                <div className="rounded-md bg-destructive/10 border border-destructive/30 p-2.5 flex gap-2">
                  <AlertCircle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
                  <p className="text-xs text-destructive">
                    This bundle is version {plan!.app_version.bundle} of the app, but “{match.name}”
                    is already at version {plan!.app_version.target}. A version has to mean the same
                    app everywhere, so it can only be imported once. Publish a new version at the
                    source and export again.
                  </p>
                </div>
              )}

              {/* What happens to rows that already exist in the target. */}
              <div className="rounded-md border border-border bg-surface/50 p-3 space-y-2">
                <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">
                  Existing records
                </p>
                <label className="flex items-start gap-2 text-sm cursor-pointer">
                  <input
                    type="radio"
                    className="mt-1 accent-primary"
                    checked={recordMode === 'merge'}
                    onChange={() => { setRecordMode('merge'); setReplaceConfirmed(false) }}
                  />
                  <span>
                    <span className="text-foreground font-medium">Merge</span> — add rows the bundle
                    has and the target does not. Rows already in the target are left exactly as they are.
                  </span>
                </label>
                {!legacy && (
                  <p className="text-[11px] text-muted-foreground">
                    This bundle carries no rows — since 2.0 records travel with the data model, and
                    a sync leaves every row where it is. This choice only applies to bundles
                    exported before the split.
                  </p>
                )}
                <label className="flex items-start gap-2 text-sm cursor-pointer">
                  <input
                    type="radio"
                    className="mt-1 accent-primary"
                    checked={recordMode === 'replace'}
                    onChange={() => setRecordMode('replace')}
                  />
                  <span>
                    <span className="text-foreground font-medium">Replace</span> — make the target
                    match the bundle: overwrite rows that exist in both and{' '}
                    <span className="text-destructive">delete rows the bundle does not have</span>.
                  </span>
                </label>
                {replaceBlocked ? (
                  <div className="rounded-md bg-destructive/10 border border-destructive/30 p-2.5 flex gap-2">
                    <AlertCircle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
                    <p className="text-xs text-destructive">
                      This bundle carries no rows, so Replace would empty every table it touches.
                      The import refuses it outright. Use Merge, and move records with a data model
                      export if that is what you meant.
                    </p>
                  </div>
                ) : recordMode === 'replace' ? (
                  <label className="flex items-start gap-2 rounded-md bg-destructive/10 border border-destructive/30 p-2.5 cursor-pointer">
                    <input
                      type="checkbox"
                      className="mt-0.5 accent-destructive"
                      checked={replaceConfirmed}
                      onChange={(e) => setReplaceConfirmed(e.target.checked)}
                    />
                    <span className="text-xs text-destructive">
                      I understand rows missing from this bundle will be permanently deleted from
                      the tables “{match.name}” uses — only the ones this bundle carries will
                      remain.
                    </span>
                  </label>
                ) : null}
              </div>

              <ImportPlanDiff plan={plan} loading={planning} />
            </>
          )}

          {mode === 'create' && (
            <Input
              label="App Name"
              placeholder="My App"
              value={appName}
              onChange={(e) => setAppName(e.target.value)}
              error={fieldErrors.app_name}
              hint="Tables are imported into this organization's schema, alongside your other apps."
              required
              autoFocus
            />
          )}

          <KnowledgeBasePlan plan={plan} />

          {/* Bundle summary */}
          <div className="rounded-md border border-border bg-surface/50 p-3 space-y-2">
            <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">
              Bundle contents
            </p>
            <div className="grid grid-cols-3 gap-x-3 gap-y-1.5">
              {counts.map(({ icon: Icon, label, value }) => (
                <div key={label} className="flex items-center gap-1.5 text-xs">
                  <Icon className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                  <span className="text-muted-foreground">{label}:</span>
                  <span className="text-foreground font-medium">{value.toLocaleString()}</span>
                </div>
              ))}
              {attachmentCount > 0 && (
                <div className="flex items-center gap-1.5 text-xs">
                  <Paperclip className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                  <span className="text-muted-foreground">Files:</span>
                  <span className="text-foreground font-medium">
                    {attachmentCount.toLocaleString()} ({formatBytes(attachmentBytes)})
                  </span>
                </div>
              )}
            </div>
            <div className="pt-2 border-t border-border/50 text-[11px] text-muted-foreground space-y-0.5">
              <p>
                <span className="text-muted-foreground/70">Source app:</span>{' '}
                <span className="text-foreground">{bundle.app?.name ?? '(unnamed)'}</span>
              </p>
              {bundle.app_version?.version_number ? (
                <p>
                  <span className="text-muted-foreground/70">App version:</span>{' '}
                  <span className="text-foreground">v{bundle.app_version.version_number}</span>
                  <span className="text-muted-foreground/70">
                    {' '}— the imported app is published at this same version here.
                  </span>
                </p>
              ) : null}
              {bundle.exported_at && (
                <p>
                  <span className="text-muted-foreground/70">Exported:</span>{' '}
                  <span className="text-foreground">{bundle.exported_at}</span>
                </p>
              )}
              {bundle.data_model?.version_number ? (
                <p>
                  <span className="text-muted-foreground/70">Built against data model:</span>{' '}
                  <span className="text-foreground">v{bundle.data_model.version_number}</span>
                </p>
              ) : null}
              {legacy && (
                <p className="text-warning">
                  This bundle predates the data model split, so it still carries its own tables and
                  rows. They are landed as a data model first, then the app is bound to them.
                </p>
              )}
              <p className="pt-1 text-muted-foreground/70">
                An app bundle carries no tables and no records — it binds to the ones this
                organization already has. Secrets, members and past version history are never
                exported (the current version <em>number</em> does travel, so the copy keeps it).
                Imported workflows and dashboards must be re-bound to a runtime in this org before
                they run. Full contract:{' '}
                <span className="text-foreground">docs/export-import.md</span>
              </p>
            </div>
          </div>

          {formError && (
            <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
              <AlertCircle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
              <p className="text-sm text-destructive">{formError}</p>
            </div>
          )}

          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" isLoading={importMutation.isPending} disabled={blocked}>
              {mode === 'update' ? 'Update App' : 'Import'}
            </Button>
          </div>
        </form>
      ) : (
        <p className="text-sm text-muted-foreground py-6 text-center">Reading bundle…</p>
      )}
    </Modal>
  )
}

/** Can this org satisfy the schema the bundle names?
 *
 *  Shown in both modes and before anything else, because since 2.0 it is the
 *  only thing that can refuse an import outright — and the fix (land the data
 *  model first) is a separate step the admin has to know to take. */
function DataModelRequirement({ plan }: { plan: ImportPlan | null }) {
  const dm = plan?.data_model
  // A 1.x bundle brings its own tables, so there is nothing it can be missing.
  if (!dm || dm.legacy_bundle) return null

  if (dm.blocked) {
    return (
      <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 space-y-2">
        <p className="flex items-center gap-1.5 text-xs font-semibold text-destructive">
          <AlertCircle className="h-4 w-4 shrink-0" />
          This organization does not have the data model this app needs
        </p>
        {dm.missing_tables.length > 0 && (
          <p className="text-xs text-destructive">
            Missing table{dm.missing_tables.length === 1 ? '' : 's'}:{' '}
            <span className="font-medium">{dm.missing_tables.join(', ')}</span>
          </p>
        )}
        {dm.missing_fields.length > 0 && (
          <p className="text-xs text-destructive">
            Missing column{dm.missing_fields.length === 1 ? '' : 's'}:{' '}
            <span className="font-medium">{dm.missing_fields.join(', ')}</span>
          </p>
        )}
        <p className="text-[11px] text-destructive/90">
          Export the data model from the source organization (Tables → Export data model) and
          import it here first, then import this app.
          {dm.bundle_version
            ? ` The bundle was built against data model v${dm.bundle_version}; this org is at ${
                dm.target_version ? `v${dm.target_version}` : 'no published version'
              }.`
            : ''}
        </p>
      </div>
    )
  }

  return (
    <div className="rounded-md border border-border bg-surface/50 p-3 space-y-1">
      <p className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">
        <Database className="h-3 w-3 shrink-0" />
        Data model
      </p>
      <p className="text-xs text-foreground">
        {dm.required.length === 0
          ? 'This app references no tables — nothing to bind.'
          : `Binds to ${dm.required.length} table${dm.required.length === 1 ? '' : 's'} already in this organization: ${dm.required.join(', ')}.`}
      </p>
      {/* A whole-org fingerprint can differ over a table this app never
          touches, so it is a note and not a refusal — the bindings above are
          what actually matter. */}
      {dm.fingerprint_matches === false && (
        <p className="flex items-start gap-1.5 text-[11px] text-warning">
          <AlertTriangle className="h-3 w-3 shrink-0 mt-0.5" />
          This org's data model differs from the one the app was exported against
          {dm.bundle_version ? ` (v${dm.bundle_version})` : ''}. The tables it needs are here, so
          the import will go through — but the two models are not identical.
        </p>
      )}
    </div>
  )
}

/** What an update does: what it creates, what it overwrites, and what it
 *  leaves alone. No schema column since 2.0 — a sync binds to the data model
 *  and never reconciles it, which is why "Will delete" only ever holds rows. */
/** What the bundle's knowledge bases will land as.
 *
 *  Shown in both modes, because the expensive answer is the same either way:
 *  whether the vectors are in the file. Without them every imported document
 *  arrives unsearchable and has to be re-embedded, which costs money — and the
 *  only moment that is worth knowing is before the import, when going back for
 *  an export with embeddings is still free. */
function KnowledgeBasePlan({ plan }: { plan: ImportPlan | null }) {
  const kb = plan?.knowledge_bases
  if (!kb || kb.count === 0) return null

  return (
    <div className="rounded-md border border-border bg-surface/50 p-3 space-y-1.5">
      <p className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">
        <BookOpen className="h-3 w-3 shrink-0" />
        Knowledge bases
      </p>
      <p className="text-xs text-foreground">
        {kb.count} knowledge base{kb.count === 1 ? '' : 's'} and {kb.documents} document
        {kb.documents === 1 ? '' : 's'}
        {kb.templates > 0 && (
          <span className="text-muted-foreground">
            {' '}(including {kb.templates} document template bank
            {kb.templates === 1 ? '' : 's'})
          </span>
        )}
        .{' '}
        {kb.embeddings_included ? (
          <span>
            Embeddings are in this file, so the documents arrive searchable at no cost — as long as
            the matching knowledge base here uses the same embedding model.
          </span>
        ) : (
          <span className="text-warning">
            This export carries no embeddings, so all {kb.chunks > 0 ? `${kb.chunks.toLocaleString()} ` : ''}
            passages have to be regenerated: the documents arrive with their text but are not
            searchable until the knowledge base is reindexed, which bills your embedding provider.
          </span>
        )}
      </p>
      <p className="text-[11px] text-muted-foreground">
        A knowledge base already here with the same name is added to, never replaced — existing
        documents and their embeddings are left exactly as they are.
      </p>
    </div>
  )
}

export function ImportPlanDiff({ plan, loading }: { plan: ImportPlan | null; loading: boolean }) {
  if (loading && !plan) {
    return (
      <p className="text-xs text-muted-foreground text-center py-3 border border-border rounded-md">
        Working out what this would change…
      </p>
    )
  }
  if (!plan) return null

  const create: string[] = [
    ...(plan.attachments.included && plan.attachments.count
      ? [`${plan.attachments.count.toLocaleString()} file(s), ${formatBytes(plan.attachments.bytes)}`]
      : []),
  ]

  const update: string[] = Object.entries(plan.replaced)
    .filter(([, n]) => n > 0)
    .map(([kind, n]) => `${n} ${kind.replace(/_/g, ' ')} replaced`)

  // Everything the sync does NOT touch. The list is the point: a sync used to
  // reconcile tables and could drop one, and the single most useful thing this
  // preview can now say is that it doesn't.
  const kept: string[] = [
    ...(plan.data_model?.required ?? []).map((t) => `Table “${t}” and its rows, untouched`),
    ...plan.preserved,
  ]

  return (
    <div className="grid grid-cols-3 gap-2">
      <DiffColumn icon={Plus} title="Will create" items={create} tone="create" />
      <DiffColumn icon={RefreshCw} title="Will replace" items={update} tone="update" />
      <DiffColumn icon={ShieldCheck} title="Left alone" items={kept} tone="create" />
    </div>
  )
}

function DiffColumn({
  icon: Icon,
  title,
  items,
  tone,
}: {
  icon: typeof Plus
  title: string
  items: string[]
  tone: 'create' | 'update' | 'delete'
}) {
  const destructive = tone === 'delete' && items.length > 0
  return (
    <div
      className={`rounded-md border p-2.5 space-y-1.5 ${
        destructive ? 'border-destructive/40 bg-destructive/5' : 'border-border bg-surface/50'
      }`}
    >
      <p
        className={`flex items-center gap-1 text-[10px] font-semibold uppercase tracking-widest ${
          destructive ? 'text-destructive' : 'text-muted-foreground'
        }`}
      >
        <Icon className="h-3 w-3 shrink-0" />
        {title}
      </p>
      {items.length === 0 ? (
        <p className="text-[11px] text-muted-foreground/70">Nothing</p>
      ) : (
        <ul className="space-y-0.5">
          {items.map((item) => (
            <li
              key={item}
              className={`text-[11px] leading-snug ${destructive ? 'text-destructive' : 'text-foreground'}`}
            >
              {item}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/** Everything the import could not carry across. An import can succeed and
 *  still have lost something — this is how it says so. */
export function ImportIssues({ issues, appName }: { issues: ImportIssue[]; appName: string }) {
  const errors = issues.filter((i) => i.severity === 'error')
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        <span className="text-foreground font-medium">{appName}</span> was imported, but{' '}
        {errors.length > 0
          ? `${errors.length} thing${errors.length === 1 ? '' : 's'} could not be created`
          : 'some things need attention'}
        .
      </p>
      <ul className="space-y-1.5 max-h-72 overflow-y-auto">
        {issues.map((issue, i) => (
          <li
            key={`${issue.kind}-${issue.entity}-${i}`}
            className={`rounded-md border p-2.5 flex gap-2 ${
              issue.severity === 'error'
                ? 'border-destructive/30 bg-destructive/10'
                : 'border-border bg-surface/50'
            }`}
          >
            {issue.severity === 'error' ? (
              <AlertCircle className="h-3.5 w-3.5 text-destructive shrink-0 mt-0.5" />
            ) : (
              <AlertTriangle className="h-3.5 w-3.5 text-warning shrink-0 mt-0.5" />
            )}
            <div className="min-w-0">
              <p className="text-xs text-foreground font-medium">
                {issue.entity}
                <span className="text-muted-foreground font-normal"> — {issue.kind.replace(/_/g, ' ')}</span>
              </p>
              <p className="text-[11px] text-muted-foreground break-words">{issue.detail}</p>
            </div>
          </li>
        ))}
      </ul>
    </div>
  )
}
