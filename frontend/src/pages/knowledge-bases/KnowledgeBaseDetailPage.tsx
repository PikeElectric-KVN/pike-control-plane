import { useState, useRef } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Plus, Upload, Trash2, RefreshCw, FileText, AlertCircle, Search, Download, FileDown } from 'lucide-react'
import { knowledgeBasesApi } from '@/api/knowledgeBases'
import type { KbDocument, KbDocumentStatus, KbSearchResult } from '@/types/knowledgeBase'
import { Button } from '@/components/ui/button'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { Modal } from '@/components/ui/modal'
import { Badge } from '@/components/ui/badge'
import { FilePreviewModal } from '@/components/tables/FileAttachmentTools'
import { useAppPermissions } from '@/hooks/useAppPermissions'

const STATUS_VARIANT: Record<KbDocumentStatus, 'success' | 'warning' | 'destructive' | 'secondary'> = {
  ready: 'success', processing: 'warning', pending: 'secondary', failed: 'destructive',
}

export function KnowledgeBaseDetailPage() {
  const { orgId, appId, kbId } = useParams<{ orgId: string; appId: string; kbId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { can } = useAppPermissions(appId)
  const fileRef = useRef<HTMLInputElement>(null)
  const [showText, setShowText] = useState(false)
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<KbSearchResult[] | null>(null)
  const [preview, setPreview] = useState<{ src: string; name: string; docId: string } | null>(null)

  const canEdit = can('knowledge_base', 'edit')
  const canRun = can('knowledge_base', 'run')
  const docsKey = ['kb-documents', appId, kbId]

  const { data: kb } = useQuery({
    queryKey: ['knowledge-base', appId, kbId],
    queryFn: () => knowledgeBasesApi.get(appId!, kbId!),
    enabled: !!appId && !!kbId,
  })
  const isTemplateBank = kb?.purpose === 'templates'
  const { data: docs = [], isLoading } = useQuery({
    queryKey: docsKey,
    queryFn: () => knowledgeBasesApi.listDocuments(appId!, kbId!),
    enabled: !!appId && !!kbId,
  })

  const refresh = () => {
    qc.invalidateQueries({ queryKey: docsKey })
    qc.invalidateQueries({ queryKey: ['knowledge-base', appId, kbId] })
  }

  const addText = useMutation({
    mutationFn: () => knowledgeBasesApi.addText(appId!, kbId!, { title: title.trim(), body }),
    onSuccess: () => { refresh(); setShowText(false); setTitle(''); setBody('') },
  })
  const addFile = useMutation({
    mutationFn: (file: File) => knowledgeBasesApi.addFile(appId!, kbId!, file),
    onSuccess: refresh,
  })
  const reindex = useMutation({
    mutationFn: (docId: string) => knowledgeBasesApi.reindex(appId!, kbId!, docId),
    onSuccess: refresh,
  })
  // Documents that aren't searchable yet — arrived by import / promotion
  // without usable vectors, or a previous embed failed.
  const unindexed = docs.filter((d) => d.status === 'pending' || d.status === 'failed').length
  const reindexPending = useMutation({
    mutationFn: () => knowledgeBasesApi.reindexPending(appId!, kbId!),
    onSuccess: refresh,
  })
  const deleteDoc = useMutation({
    mutationFn: (docId: string) => knowledgeBasesApi.deleteDocument(appId!, kbId!, docId),
    onSuccess: refresh,
  })
  const search = useMutation({
    mutationFn: () => knowledgeBasesApi.search(appId!, kbId!, query.trim(), 5),
    onSuccess: (r) => setResults(r),
  })
  const exportChunks = useMutation({
    mutationFn: (docId: string) => knowledgeBasesApi.exportChunks(appId!, kbId!, docId),
  })
  const downloadOriginal = useMutation({
    mutationFn: (d: KbDocument) => knowledgeBasesApi.downloadFile(appId!, kbId!, d.id, d.source_filename ?? d.title),
  })
  // Resolve a fresh short-lived URL on every open (SAS URLs expire) and hand
  // it to the same FilePreviewModal tables use — images zoom/pan, PDFs iframe.
  const viewOriginal = useMutation({
    mutationFn: (d: KbDocument) => knowledgeBasesApi.getFileUrl(appId!, kbId!, d.id),
    onSuccess: (u, d) => setPreview({ src: u.url, name: u.filename || d.source_filename || d.title, docId: d.id }),
  })

  const downloadChunk = (r: KbSearchResult) => {
    const blob = new Blob([JSON.stringify(r, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `kb-chunk-${r.document_id.slice(0, 8)}-${r.chunk_index}.json`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="space-y-4">
      <button
        onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/knowledge-bases`)}
        className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-3.5 w-3.5" /> Knowledge bases
      </button>

      <PageHeader
        title={kb?.name ?? 'Knowledge base'}
        description={
          isTemplateBank
            ? 'Word (.docx) templates for Generate Document workflow steps — stored as-is, not embedded.'
            : (kb?.description || 'Add sources (paste text or upload files). They are chunked, embedded, and searchable by agents.')
        }
        actions={canEdit ? (
          <div className="flex items-center gap-2">
            <input
              ref={fileRef}
              type="file"
              className="hidden"
              accept={isTemplateBank ? '.docx' : '.txt,.md,.csv,.xlsx,.xls,.pdf,.docx'}
              onChange={(e) => { const f = e.target.files?.[0]; if (f) addFile.mutate(f); e.target.value = '' }}
            />
            {unindexed > 0 && (
              <Button variant="outline" onClick={() => reindexPending.mutate()} isLoading={reindexPending.isPending}
                title="Embed the documents that aren't searchable yet, with this app's embeddings settings">
                <RefreshCw className="h-4 w-4 mr-1.5" />Reindex pending ({unindexed})
              </Button>
            )}
            <Button variant="outline" onClick={() => fileRef.current?.click()} isLoading={addFile.isPending}>
              <Upload className="h-4 w-4 mr-1.5" />{isTemplateBank ? 'Upload template' : 'Upload file'}
            </Button>
            {!isTemplateBank && (
              <Button onClick={() => setShowText(true)}><Plus className="h-4 w-4 mr-1.5" />Add text</Button>
            )}
          </div>
        ) : null}
      />

      {addFile.isError && (
        <p className="text-xs text-destructive flex items-center gap-1">
          <AlertCircle className="h-3 w-3 shrink-0" />
          Upload failed — {(addFile.error as Error)?.message || 'check the file type/size and that the Azure OpenAI (embeddings) integration is configured.'}
        </p>
      )}
      {exportChunks.isError && (
        <p className="text-xs text-destructive flex items-center gap-1">
          <AlertCircle className="h-3 w-3 shrink-0" />
          Chunk export failed — {(exportChunks.error as Error)?.message || 'try again.'}
        </p>
      )}
      {downloadOriginal.isError && (
        <p className="text-xs text-destructive flex items-center gap-1">
          <AlertCircle className="h-3 w-3 shrink-0" />
          File download failed — {(downloadOriginal.error as Error)?.message || 'the original file may no longer be available.'}
        </p>
      )}
      {viewOriginal.isError && (
        <p className="text-xs text-destructive flex items-center gap-1">
          <AlertCircle className="h-3 w-3 shrink-0" />
          Could not open the file — {(viewOriginal.error as Error)?.message || 'the original file may no longer be available.'}
        </p>
      )}

      {reindexPending.data && (
        <p className={`text-xs flex items-center gap-1 ${reindexPending.data.failed ? 'text-destructive' : 'text-muted-foreground'}`}>
          <AlertCircle className="h-3 w-3 shrink-0" />
          Reindexed {reindexPending.data.reindexed} document(s)
          {reindexPending.data.failed ? ` · ${reindexPending.data.failed} failed — ${reindexPending.data.errors[0] ?? ''}` : '.'}
        </p>
      )}

      {/* Sources */}
      {isLoading ? (
        <p className="text-sm text-muted-foreground px-1">Loading…</p>
      ) : docs.length === 0 ? (
        <EmptyState
          icon={FileText}
          title={isTemplateBank ? 'No templates yet' : 'No sources yet'}
          description={
            isTemplateBank
              ? 'Upload a .docx template to use in Generate Document workflow steps.'
              : 'Add text or upload a file (txt, md, csv, xlsx, pdf, docx).'
          }
        />
      ) : (
        <div className="rounded-lg border border-border bg-surface divide-y divide-border">
          {docs.map((d: KbDocument) => (
            <div key={d.id} className="flex items-center gap-3 px-3 py-2.5">
              <FileText className="h-4 w-4 text-muted-foreground shrink-0" />
              <div className="min-w-0 flex-1">
                {d.source_attachment_id != null ? (
                  <button
                    onClick={() => viewOriginal.mutate(d)}
                    disabled={viewOriginal.isPending}
                    title="View original file"
                    className="block max-w-full text-sm text-primary hover:underline truncate text-left"
                  >
                    {d.title}
                  </button>
                ) : (
                  <p className="text-sm text-foreground truncate">{d.title}</p>
                )}
                <p className="text-[11px] text-muted-foreground">
                  {d.source_type === 'file' ? (d.source_filename || 'file') : 'pasted text'} · {d.chunk_count} chunk{d.chunk_count !== 1 ? 's' : ''} · {d.char_count.toLocaleString()} chars
                  {d.status === 'failed' && d.error ? ` · ${d.error.slice(0, 120)}` : ''}
                </p>
              </div>
              <Badge variant={STATUS_VARIANT[d.status]} className="text-[10px]">{d.status}</Badge>
              {/* Downloads are view-level — deliberately outside the canEdit block */}
              <div className="flex items-center gap-1 shrink-0">
                <button
                  onClick={() => exportChunks.mutate(d.id)}
                  disabled={exportChunks.isPending || d.status !== 'ready' || d.chunk_count === 0}
                  title="Download chunks JSON"
                  className="p-1 rounded text-muted-foreground/60 hover:text-foreground hover:bg-muted/40 disabled:opacity-40 disabled:hover:text-muted-foreground/60 disabled:hover:bg-transparent"
                >
                  <Download className="h-3.5 w-3.5" />
                </button>
                {d.source_attachment_id != null && (
                  <button
                    onClick={() => downloadOriginal.mutate(d)}
                    disabled={downloadOriginal.isPending}
                    title="Download original file"
                    className="p-1 rounded text-muted-foreground/60 hover:text-foreground hover:bg-muted/40 disabled:opacity-40"
                  >
                    <FileDown className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
              {canEdit && (
                <div className="flex items-center gap-1 shrink-0">
                  <button onClick={() => reindex.mutate(d.id)} disabled={reindex.isPending} title="Reindex" className="p-1 rounded text-muted-foreground/60 hover:text-foreground hover:bg-muted/40">
                    <RefreshCw className="h-3.5 w-3.5" />
                  </button>
                  <button onClick={() => { if (confirm(`Delete "${d.title}"?`)) deleteDoc.mutate(d.id) }} title="Delete" className="p-1 rounded text-muted-foreground/60 hover:text-destructive hover:bg-destructive/10">
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Retrieval playground */}
      {canRun && docs.some((d) => d.status === 'ready') && (
        <div className="rounded-lg border border-border bg-surface p-3 space-y-2">
          <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Test retrieval</p>
          <div className="flex items-center gap-2">
            <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Ask a question to preview what an agent would retrieve…"
              onKeyDown={(e) => { if (e.key === 'Enter' && query.trim()) search.mutate() }} />
            <Button variant="outline" onClick={() => search.mutate()} isLoading={search.isPending} disabled={!query.trim()}>
              <Search className="h-4 w-4 mr-1.5" />Search
            </Button>
          </div>
          {results && (
            results.length === 0 ? (
              <p className="text-xs text-muted-foreground italic">No matches.</p>
            ) : (
              <div className="space-y-1.5">
                {results.map((r, i) => (
                  <div key={i} className="rounded-md border border-border/60 bg-background px-2.5 py-2">
                    <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                      <span className="font-medium text-foreground/80">{r.source_title}</span>
                      <div className="flex items-center gap-1.5">
                        <span>score {r.score.toFixed(3)}</span>
                        <button
                          onClick={() => downloadChunk(r)}
                          title="Download this chunk (text + metadata) as JSON"
                          className="p-1 rounded text-muted-foreground/60 hover:text-foreground hover:bg-muted/40"
                        >
                          <Download className="h-3 w-3" />
                        </button>
                      </div>
                    </div>
                    <p className="text-xs text-foreground/80 mt-1 line-clamp-3">{r.content}</p>
                  </div>
                ))}
              </div>
            )
          )}
        </div>
      )}

      {preview && (
        <FilePreviewModal
          open
          src={preview.src}
          fileName={preview.name}
          appId={appId}
          onClose={() => setPreview(null)}
          // KB file URLs are cross-origin SAS links the docx renderer can't
          // fetch() — hand it the KB-scoped authenticated byte endpoint.
          fetchBytes={() => knowledgeBasesApi.getFileBlob(appId!, kbId!, preview.docId)}
        />
      )}

      <Modal open={showText} onClose={() => setShowText(false)} title="Add text source" size="md">
        <div className="space-y-3">
          <div>
            <label className="text-xs font-medium text-muted-foreground block mb-1">Title</label>
            <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Refund policy" autoFocus />
          </div>
          <div>
            <label className="text-xs font-medium text-muted-foreground block mb-1">Content</label>
            <Textarea value={body} onChange={(e) => setBody(e.target.value)} rows={10} placeholder="Paste the document text…" />
          </div>
          {addText.isError && <p className="text-xs text-destructive flex items-center gap-1"><AlertCircle className="h-3 w-3" />Failed — {(addText.error as Error)?.message || 'check that the Azure OpenAI (embeddings) integration is configured in App Settings › Integrations.'}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setShowText(false)}>Cancel</Button>
            <Button onClick={() => addText.mutate()} isLoading={addText.isPending} disabled={!title.trim() || !body.trim()}>Add</Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
