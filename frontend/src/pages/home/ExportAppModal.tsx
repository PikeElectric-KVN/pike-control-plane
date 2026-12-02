import { useEffect, useState } from 'react'
import { AlertCircle, BookOpen, Database, Download, Paperclip } from 'lucide-react'
import { appsApi, type ExportManifest } from '@/api/apps'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/modal'
import { formatBytes } from '@/lib/zipManifest'
import { bundleCountItems, type ParsedBundle } from './ImportAppModal'

interface ExportAppModalProps {
  app: { id: string; name: string } | null
  onClose: () => void
}

/** Choose what an app export includes, see what it will cost, then download it.
 *
 *  The preview comes from `/export/manifest` — counts and sizes only. The
 *  bundle itself is never pulled into the browser: the download streams from
 *  the server straight to disk. */
export function ExportAppModal({ app, onClose }: ExportAppModalProps) {
  const [manifest, setManifest] = useState<ExportManifest | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [downloading, setDownloading] = useState(false)
  // Off by default: attachments are usually the bulk of the bytes, and these
  // are only the files uploaded to the app itself — files in a record's cell
  // belong to the data model and travel with it.
  const [includeAttachments, setIncludeAttachments] = useState(false)
  // Also off by default, and for a sharper reason: a 1536-float vector is ~20 KB
  // of text, so a large knowledge base dwarfs everything else in the file. The
  // target can always rebuild them from the document text that travels anyway —
  // at the cost of re-embedding, which is the trade this checkbox is.
  const [includeKbEmbeddings, setIncludeKbEmbeddings] = useState(false)

  useEffect(() => {
    if (!app) {
      setManifest(null)
      setError(null)
      setIncludeAttachments(false)
      setIncludeKbEmbeddings(false)
      return
    }
    setLoading(true)
    setError(null)
    appsApi
      .exportManifest(app.id)
      .then(setManifest)
      .catch(() => setError('Could not load this app for export.'))
      .finally(() => setLoading(false))
  }, [app])

  const counts = manifest ? bundleCountItems(manifest as ParsedBundle) : []
  const attachmentCount = manifest?.counts?.attachments ?? 0
  const attachmentBytes = manifest?.counts?.attachment_bytes ?? 0
  const kbDocuments = manifest?.counts?.kb_documents ?? 0
  const chunkCount = manifest?.counts?.kb_chunks ?? 0
  // Roughly what the vectors add: a 1536-dim float4 renders as ~20 KB of text
  // per chunk. An estimate is enough — the point is the order of magnitude.
  const chunkBytes = chunkCount * 20 * 1024
  // The data model this export is bound to: the version its table references
  // were resolved against, and the tables it names.
  const model = (manifest as ParsedBundle | null)?.data_model
  const referenced = model?.tables?.length ?? 0

  const download = async () => {
    if (!app) return
    setDownloading(true)
    setError(null)
    try {
      await appsApi.exportApp('', app.id, {
        includeAttachments,
        includeKbEmbeddings,
        filename: `pike-app-${slug(app.name)}-${app.id.slice(0, 8)}.zip`,
      })
      onClose()
    } catch {
      setError('The export failed. Nothing was downloaded.')
    } finally {
      setDownloading(false)
    }
  }

  return (
    <Modal open={!!app} onClose={onClose} title="Export App" size="md">
      {loading ? (
        <p className="text-sm text-muted-foreground py-6 text-center">Preparing export…</p>
      ) : error && !manifest ? (
        <div className="space-y-4">
          <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
            <AlertCircle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
            <p className="text-sm text-destructive">{error}</p>
          </div>
          <div className="flex justify-end">
            <Button variant="outline" onClick={onClose}>Close</Button>
          </div>
        </div>
      ) : manifest ? (
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Downloading <span className="text-foreground font-medium">{app?.name}</span> as a Pike
            export bundle (.zip).
          </p>

          {/* What always travels — the app's structure. */}
          <div className="rounded-md border border-border bg-surface/50 p-3 space-y-2">
            <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">
              Always included
            </p>
            <div className="grid grid-cols-3 gap-x-3 gap-y-1.5">
              {counts.map(({ icon: Icon, label, value }) => (
                <div key={label} className="flex items-center gap-1.5 text-xs">
                  <Icon className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                  <span className="text-muted-foreground">{label}:</span>
                  <span className="text-foreground font-medium">{value}</span>
                </div>
              ))}
            </div>
          </div>

          {/* The schema this export does NOT carry, and what it expects to find
              on the other side instead. */}
          <div className="rounded-md border border-border bg-surface/50 p-3 space-y-1.5">
            <p className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">
              <Database className="h-3 w-3 shrink-0" />
              Data model
            </p>
            <p className="text-xs text-foreground">
              {referenced === 0
                ? 'This app references no tables.'
                : `Names ${referenced} table${referenced === 1 ? '' : 's'} it needs — their structure and rows are not in this file.`}
              {model?.version_number ? (
                <span className="text-muted-foreground">
                  {' '}Bound to data model <span className="text-foreground">v{model.version_number}</span>.
                </span>
              ) : (
                <span className="text-muted-foreground">
                  {' '}This organization's data model has never been published, so the bundle carries no
                  version to compare against.
                </span>
              )}
            </p>
            <p className="text-[11px] text-muted-foreground">
              The target organization must already hold these tables — import a data model export
              there first (Tables → Export data model), or the app import is refused by name.
            </p>
          </div>

          {/* What the user chooses. */}
          <div className="rounded-md border border-border bg-surface/50 p-3 space-y-2.5">
            <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">
              Optional contents
            </p>
            <label
              className={`flex items-start gap-2 text-sm ${
                attachmentCount ? 'cursor-pointer' : 'cursor-not-allowed opacity-60'
              }`}
            >
              <input
                type="checkbox"
                className="mt-0.5 accent-primary"
                checked={includeAttachments}
                disabled={!attachmentCount}
                onChange={(e) => setIncludeAttachments(e.target.checked)}
              />
              <span className="flex items-center gap-1.5">
                <Paperclip className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                <span className="text-foreground font-medium">Include attachments</span>
                <span className="text-muted-foreground">
                  {attachmentCount
                    ? `— ${attachmentCount.toLocaleString()} file${
                        attachmentCount === 1 ? '' : 's'
                      }, ${formatBytes(attachmentBytes)}`
                    : '— none held by this app'}
                </span>
              </span>
            </label>
            <p className="text-[11px] text-muted-foreground pt-1 border-t border-border/50">
              Only files uploaded to the app itself. A file sitting in a record's cell belongs to
              that record, so it travels with the data model instead. Document templates are an
              exception: they always travel, so imported workflows can still generate documents.
            </p>

            <label
              className={`flex items-start gap-2 text-sm pt-2 border-t border-border/50 ${
                chunkCount ? 'cursor-pointer' : 'cursor-not-allowed opacity-60'
              }`}
            >
              <input
                type="checkbox"
                className="mt-0.5 accent-primary"
                checked={includeKbEmbeddings}
                disabled={!chunkCount}
                onChange={(e) => setIncludeKbEmbeddings(e.target.checked)}
              />
              <span className="flex items-center gap-1.5">
                <BookOpen className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                <span className="text-foreground font-medium">Include knowledge base embeddings</span>
                <span className="text-muted-foreground">
                  {chunkCount
                    ? `— ${chunkCount.toLocaleString()} passage${
                        chunkCount === 1 ? '' : 's'
                      }, roughly ${formatBytes(chunkBytes)}`
                    : '— nothing embedded in this app'}
                </span>
              </span>
            </label>
            <p className="text-[11px] text-muted-foreground">
              {kbDocuments > 0
                ? `Knowledge bases and all ${kbDocuments.toLocaleString()} document${
                    kbDocuments === 1 ? '' : 's'
                  } travel either way, text included. `
                : 'Knowledge bases and their documents travel either way, text included. '}
              Without the embeddings the documents arrive unsearchable until the target reindexes
              them, which bills its embedding provider; with them, the target spends nothing —
              as long as it embeds with the same model.
            </p>

            <p className="text-[11px] text-muted-foreground pt-1 border-t border-border/50">
              Secrets, members and past version history are never exported. The app's current
              version <em>number</em> does travel, so wherever this bundle is imported it lands on
              the same version — and an app already on that version will refuse it. Full contract:{' '}
              <span className="text-foreground">docs/export-import.md</span>
            </p>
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
      ) : null}
    </Modal>
  )
}

/** Filename-safe app slug, mirroring the backend's `slugify`. */
function slug(name: string): string {
  return (name || 'app')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/_+/g, '_')
    .replace(/^_|_$/g, '')
    .slice(0, 40) || 'app'
}
