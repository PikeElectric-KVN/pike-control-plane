/** Publishing, exporting and importing the ORG's data model.
 *
 *  The data model is its own asset: one version number for the whole org,
 *  shared by every app in it. An app bundle names the tables it uses and binds
 *  to what the target already has — the schema itself moves through here.
 */
import { useEffect, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { AlertCircle, AlertTriangle, Check, Database, Download, Upload } from 'lucide-react'
import { dataModelApi } from '@/api/tables'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/modal'
import { Textarea } from '@/components/ui/input'
import { readBundleManifest } from '@/lib/zipManifest'
import type {
  DataModelStatus, DataModelManifest, DataModelImportPlan, DataModelImportResult, Table,
} from '@/types'

/** The org's version at a glance, and whether it still means what it says.
 *
 *  Both halves are shown because the number alone can be wrong: an org can sit
 *  at v7 and no longer be v7, and the fingerprint is the only thing that
 *  catches it. */
export function DataModelChip({ status }: { status: DataModelStatus | undefined }) {
  // Quiet on purpose: the version is bookkeeping that Promote looks after.
  // Nothing at all until there is one.
  if (!status?.version_number) return null
  return (
    <span
      className="inline-flex items-center gap-1 text-xs text-muted-foreground"
      title={status.drifted
        ? `Tables changed since data model v${status.version_number} (published as ${short(status.published_fingerprint)}, now ${short(status.current_fingerprint)}). Promoting publishes the next version.`
        : `Data model v${status.version_number}, published ${status.published_at ?? ''}`}
    >
      <Database className="h-3 w-3" />
      Model v{status.version_number}
      {status.drifted && <span className="text-warning">· changed</span>}
    </span>
  )
}

function short(fingerprint: string | null): string {
  return fingerprint ? fingerprint.slice(0, 12) : '—'
}

/** The server's own message for a refusal, which is the useful one here: a
 *  version conflict or an unbindable table names what went wrong far better
 *  than any sentence this file could write. */
function apiMessage(err: unknown, fallback: string): string {
  const e = err as { response?: { data?: { error?: { message?: string }; detail?: string } } }
  return e?.response?.data?.error?.message ?? e?.response?.data?.detail ?? fallback
}

/** Mint the next version. Deliberately a decision, not a side effect of
 *  editing a table: a number that moved on its own would say nothing. */
export function PublishDataModelModal({
  orgId, status, open, onClose, onPublished,
}: {
  orgId: string
  status: DataModelStatus | undefined
  open: boolean
  onClose: () => void
  onPublished: () => void
}) {
  const [notes, setNotes] = useState('')
  const [error, setError] = useState<string | null>(null)
  const next = (status?.version_number ?? 0) + 1

  const publish = useMutation({
    mutationFn: () => dataModelApi.publish(orgId, notes),
    onSuccess: () => { setNotes(''); onPublished(); onClose() },
    onError: (err: unknown) => setError(apiMessage(err, 'Publish failed.')),
  })

  return (
    <Modal open={open} onClose={onClose} title="Publish Data Model" size="sm">
      <div className="space-y-4">
        <p className="text-sm text-muted-foreground">
          This stamps the organization's tables, columns and relationships as{' '}
          <span className="text-foreground font-medium">v{next}</span>. Anywhere this model is
          imported lands on the same number, so two installs reporting v{next} can be compared —
          and the fingerprint taken with it is what proves they match.
        </p>
        {status?.drifted && (
          <p className="text-xs text-warning">
            The schema has changed since v{status.version_number} was published. Publishing again
            is how that change becomes shippable.
          </p>
        )}
        <Textarea
          label="Release notes (optional)"
          placeholder="What changed in this version?"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
        />
        {error && <p className="text-sm text-destructive">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="outline" type="button" onClick={onClose}>Cancel</Button>
          <Button type="button" isLoading={publish.isPending} onClick={() => { setError(null); publish.mutate() }}>
            Publish v{next}
          </Button>
        </div>
      </div>
    </Modal>
  )
}

/** Download the whole model. Schema always; rows are opt-in per table.
 *
 *  The whole model and not a selection, because the version number on the file
 *  names the org's schema — a partial export carrying that number would make
 *  the number mean two different things. */
export function ExportDataModelModal({
  orgId, orgName, status, tables, open, onClose,
}: {
  orgId: string
  orgName?: string
  status: DataModelStatus | undefined
  tables: Table[]
  open: boolean
  onClose: () => void
}) {
  const [recordTables, setRecordTables] = useState<Set<string>>(new Set())
  const [includeAttachments, setIncludeAttachments] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [downloading, setDownloading] = useState(false)

  useEffect(() => {
    if (!open) { setRecordTables(new Set()); setIncludeAttachments(false); setError(null) }
  }, [open])

  const toggle = (id: string) =>
    setRecordTables((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })

  const download = async () => {
    setDownloading(true)
    setError(null)
    try {
      const tag = status?.version_number ? `v${status.version_number}` : 'unversioned'
      await dataModelApi.exportModel(orgId, {
        recordTables: [...recordTables],
        includeAttachments,
        filename: `pike-data-model-${slug(orgName ?? 'org')}-${orgId.slice(0, 8)}-${tag}.zip`,
      })
      onClose()
    } catch {
      setError('The export failed. Nothing was downloaded.')
    } finally {
      setDownloading(false)
    }
  }

  return (
    <Modal open={open} onClose={onClose} title="Export Data Model" size="md">
      <div className="space-y-4">
        <p className="text-sm text-muted-foreground">
          Every table in this organization, with its columns and relationships
          {status?.version_number ? <> , as <span className="text-foreground font-medium">v{status.version_number}</span></> : null}.
          {status?.drifted && (
            <span className="text-warning">
              {' '}The schema has changed since that version was published, so the file will carry
              a version number that no longer describes it exactly.
            </span>
          )}
        </p>

        <div className="rounded-md border border-border bg-surface/50 p-3 space-y-2">
          <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">
            Rows — choose per table
          </p>
          <p className="text-[11px] text-muted-foreground">
            Structure always travels. Rows only for the tables you pick here: moving a schema
            between environments usually wants none, cloning an org usually wants the reference
            data and not the transactional history.
          </p>
          <div className="flex gap-2 pt-1">
            <Button type="button" size="sm" variant="outline"
                    onClick={() => setRecordTables(new Set(tables.map((t) => t.id)))}>
              Select all
            </Button>
            <Button type="button" size="sm" variant="outline" onClick={() => setRecordTables(new Set())}>
              None
            </Button>
          </div>
          <div className="max-h-56 overflow-y-auto space-y-1 pt-1">
            {tables.map((t) => (
              <label key={t.id} className="flex items-center gap-2 text-sm cursor-pointer">
                <input
                  type="checkbox"
                  className="accent-primary"
                  checked={recordTables.has(t.id)}
                  onChange={() => toggle(t.id)}
                />
                <span className="text-foreground">{t.name}</span>
                <span className="text-muted-foreground text-xs">{t.fields?.length ?? 0} fields</span>
              </label>
            ))}
          </div>
          <label className="flex items-center gap-2 text-sm cursor-pointer pt-2 border-t border-border/50">
            <input
              type="checkbox"
              className="accent-primary"
              checked={includeAttachments}
              onChange={(e) => setIncludeAttachments(e.target.checked)}
            />
            <span className="text-foreground">Include files held in record cells</span>
          </label>
        </div>

        {error && (
          <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
            <AlertCircle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
            <p className="text-sm text-destructive">{error}</p>
          </div>
        )}

        <div className="flex justify-end gap-2">
          <Button variant="outline" type="button" onClick={onClose}>Cancel</Button>
          <Button type="button" onClick={download} isLoading={downloading}>
            <Download className="h-3.5 w-3.5" />
            Download
          </Button>
        </div>
      </div>
    </Modal>
  )
}

/** Land a model bundle in this org, converging onto it by name.
 *
 *  Never drops: a table the org already has is matched and extended, a missing
 *  one is created, and a column the bundle does not mention survives. */
export function ImportDataModelModal({
  orgId, file, onClose, onImported,
}: {
  orgId: string
  file: File | null
  onClose: () => void
  onImported: (result: DataModelImportResult) => void
}) {
  const [manifest, setManifest] = useState<DataModelManifest | null>(null)
  const [plan, setPlan] = useState<DataModelImportPlan | null>(null)
  const [parseError, setParseError] = useState<string | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [recordMode, setRecordMode] = useState<'merge' | 'replace'>('merge')

  useEffect(() => {
    if (!file) {
      setManifest(null); setPlan(null); setParseError(null)
      setFormError(null); setRecordMode('merge')
      return
    }
    let cancelled = false
    readBundleManifest(file)
      .then((parsed) => {
        if (cancelled) return
        const mf = parsed as DataModelManifest
        if (mf.kind !== 'pike-data-model') {
          setParseError(
            mf.pike_export_version
              ? 'This is an app bundle, not a data model bundle. Import it from the Apps screen.'
              : 'This file is not a Pike data model bundle.',
          )
          return
        }
        setManifest(mf)
        dataModelApi
          .importPlan(orgId, parsed)
          .then((res) => { if (!cancelled) setPlan(res) })
          .catch(() => { /* the plan is advisory; the import itself still validates */ })
      })
      .catch((e: Error) => { if (!cancelled) setParseError(e.message) })
    return () => { cancelled = true }
  }, [file, orgId])

  const run = useMutation({
    mutationFn: () => dataModelApi.importModel(orgId, file!, recordMode),
    onSuccess: onImported,
    onError: (err: unknown) => setFormError(apiMessage(err, 'Import failed.')),
  })

  const blocked = !!plan?.version?.blocked

  return (
    <Modal open={!!file} onClose={onClose} title="Import Data Model" size="md">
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
      ) : manifest ? (
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">
            From <span className="text-foreground font-medium">{manifest.org?.name ?? 'another organization'}</span>
            {manifest.data_model_version?.version_number
              ? <> at <span className="text-foreground font-medium">v{manifest.data_model_version.version_number}</span></>
              : ' (unversioned)'}
            {manifest.data_model_version?.drifted && (
              <span className="text-warning">
                {' '}— the source had changed since it published that version, so the number does not
                describe this file exactly.
              </span>
            )}
          </p>

          {blocked && (
            <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
              <AlertCircle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
              <p className="text-xs text-destructive">
                This bundle is data model v{plan!.version.bundle}, and this organization is already
                at v{plan!.version.target}. A version only identifies a schema while it lands
                somewhere once, so it cannot be imported again. Publish a newer version at the
                source and export it.
              </p>
            </div>
          )}

          {plan && <ModelPlanDiff plan={plan} />}

          {(manifest.counts?.records ?? 0) > 0 && (
            <div className="rounded-md border border-border bg-surface/50 p-3 space-y-2">
              <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">
                Existing rows
              </p>
              <label className="flex items-start gap-2 text-sm cursor-pointer">
                <input type="radio" className="mt-1 accent-primary" checked={recordMode === 'merge'}
                       onChange={() => setRecordMode('merge')} />
                <span>
                  <span className="text-foreground font-medium">Merge</span> — add the bundle's rows,
                  leave rows already here alone.
                </span>
              </label>
              <label className="flex items-start gap-2 text-sm cursor-pointer">
                <input type="radio" className="mt-1 accent-primary" checked={recordMode === 'replace'}
                       onChange={() => setRecordMode('replace')} />
                <span>
                  <span className="text-foreground font-medium">Replace</span> — make each table the
                  bundle carries match it, {' '}
                  <span className="text-destructive">deleting rows the bundle does not have</span>.
                </span>
              </label>
            </div>
          )}

          {formError && (
            <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
              <AlertCircle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
              <p className="text-sm text-destructive">{formError}</p>
            </div>
          )}

          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={onClose}>Cancel</Button>
            <Button type="button" disabled={blocked} isLoading={run.isPending}
                    onClick={() => { setFormError(null); run.mutate() }}>
              <Upload className="h-3.5 w-3.5" />
              Import
            </Button>
          </div>
        </div>
      ) : (
        <p className="text-sm text-muted-foreground py-6 text-center">Reading bundle…</p>
      )}
    </Modal>
  )
}

/** What the import would do. Three lists, and the third is the one people get
 *  wrong: converge never drops, so a column this org has and the bundle does
 *  not simply stays — the difference between expecting a mirror and expecting
 *  a merge. */
export function ModelPlanDiff({ plan }: { plan: DataModelImportPlan }) {
  const create = [
    ...plan.tables.create.map((t) => `Table “${t}”`),
    ...plan.columns.add.map((c) => `${c.table}.${c.column} (${c.to})`),
    ...(plan.relationships.add ? [`${plan.relationships.add} relationship(s)`] : []),
    ...(plan.records.estimate ? [`Up to ${plan.records.estimate.toLocaleString()} row(s)`] : []),
  ]
  const keep = [
    ...plan.tables.match.map((t) => `Table “${t}” matched by name`),
    ...plan.columns_extra.map((c) => `${c.table}.${c.column} (${c.from}) — not in the bundle, kept`),
  ]
  const refused = plan.columns.retype_refused.map(
    (c) => `${c.table}.${c.column}: ${c.from} → ${c.to}`,
  )

  return (
    <div className="space-y-2">
      <div className="grid grid-cols-2 gap-2">
        <PlanColumn title="Will create" items={create} />
        <PlanColumn title="Left as they are" items={keep} />
      </div>
      {refused.length > 0 && (
        <div className="rounded-md border border-warning/40 bg-warning/5 p-2.5 space-y-1">
          <p className="flex items-center gap-1 text-[10px] font-semibold uppercase tracking-widest text-warning">
            <AlertTriangle className="h-3 w-3 shrink-0" />
            Type changes not applied
          </p>
          {refused.map((r) => (
            <p key={r} className="text-[11px] text-foreground leading-snug">{r}</p>
          ))}
          <p className="text-[11px] text-muted-foreground">
            The thing on the other side of a retyped column is somebody's records, so the import
            leaves these alone and tells you instead.
          </p>
        </div>
      )}
      <p className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
        <Check className="h-3 w-3 text-success shrink-0" />
        Nothing is dropped: no table, no column and no row is removed by this import.
      </p>
    </div>
  )
}

function PlanColumn({ title, items }: { title: string; items: string[] }) {
  return (
    <div className="rounded-md border border-border bg-surface/50 p-2.5 space-y-1.5">
      <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">
        {title}
      </p>
      {items.length === 0 ? (
        <p className="text-[11px] text-muted-foreground/70">Nothing</p>
      ) : (
        <ul className="space-y-0.5">
          {items.map((item) => (
            <li key={item} className="text-[11px] leading-snug text-foreground">{item}</li>
          ))}
        </ul>
      )}
    </div>
  )
}

/** Filename-safe org slug, mirroring the backend's `slugify`. */
function slug(name: string): string {
  return (name || 'org')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/_+/g, '_')
    .replace(/^_|_$/g, '')
    .slice(0, 40) || 'org'
}
