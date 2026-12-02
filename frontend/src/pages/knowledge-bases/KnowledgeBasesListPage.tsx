import { useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { BookOpenCheck, Plus, Trash2, FileText } from 'lucide-react'
import { knowledgeBasesApi } from '@/api/knowledgeBases'
import type { KnowledgeBase } from '@/types/knowledgeBase'
import { Button } from '@/components/ui/button'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { Modal } from '@/components/ui/modal'
import { useAppPermissions } from '@/hooks/useAppPermissions'

export function KnowledgeBasesListPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { can } = useAppPermissions(appId)
  const [showCreate, setShowCreate] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')

  const { data: kbs = [], isLoading } = useQuery({
    queryKey: ['knowledge-bases', appId],
    queryFn: () => knowledgeBasesApi.list(appId!),
    enabled: !!appId,
  })

  const createMutation = useMutation({
    mutationFn: () => knowledgeBasesApi.create(appId!, { name: name.trim(), description: description.trim() || undefined }),
    onSuccess: (kb) => {
      qc.invalidateQueries({ queryKey: ['knowledge-bases', appId] })
      setShowCreate(false); setName(''); setDescription('')
      navigate(`/orgs/${orgId}/apps/${appId}/knowledge-bases/${kb.id}`)
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (kbId: string) => knowledgeBasesApi.remove(appId!, kbId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['knowledge-bases', appId] }),
  })

  const canCreate = can('knowledge_base', 'create')
  const canDelete = can('knowledge_base', 'delete')

  return (
    <div className="space-y-4">
      <PageHeader
        title="Knowledge Bases"
        description="Curated documents your agents can search to ground their answers (RAG)."
        actions={canCreate ? (
          <Button onClick={() => setShowCreate(true)}><Plus className="h-4 w-4 mr-1.5" />New knowledge base</Button>
        ) : null}
      />

      {isLoading ? (
        <p className="text-sm text-muted-foreground px-1">Loading…</p>
      ) : kbs.length === 0 ? (
        <EmptyState
          icon={BookOpenCheck}
          title="No knowledge bases yet"
          description="Create one, then add documents (paste text or upload files). Attach the search tool to an agent so it can cite them."
        />
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {kbs.map((kb: KnowledgeBase) => (
            <div
              key={kb.id}
              onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/knowledge-bases/${kb.id}`)}
              className="group rounded-lg border border-border bg-surface hover:border-primary/40 transition-colors p-4 cursor-pointer"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <BookOpenCheck className="h-4 w-4 text-primary shrink-0" />
                  <h3 className="text-sm font-semibold text-foreground truncate">{kb.name}</h3>
                  {kb.purpose === 'templates' && (
                    <span className="shrink-0 text-[10px] font-medium px-1.5 py-0.5 rounded bg-primary/10 text-primary">Templates</span>
                  )}
                </div>
                {canDelete && (
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      if (confirm(`Delete knowledge base "${kb.name}"? All its documents and embeddings are removed.`)) deleteMutation.mutate(kb.id)
                    }}
                    className="opacity-0 group-hover:opacity-100 p-1 rounded text-muted-foreground/50 hover:text-destructive hover:bg-destructive/10 transition-all"
                    title="Delete"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
              {kb.description && <p className="text-xs text-muted-foreground mt-1.5 line-clamp-2">{kb.description}</p>}
              <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground/70 mt-3">
                <FileText className="h-3 w-3" />
                {kb.document_count} document{kb.document_count !== 1 ? 's' : ''}
                <span className="mx-1">·</span>
                {kb.embedding_model}
              </div>
            </div>
          ))}
        </div>
      )}

      <Modal open={showCreate} onClose={() => setShowCreate(false)} title="New knowledge base" size="sm">
        <div className="space-y-3">
          <div>
            <label className="text-xs font-medium text-muted-foreground block mb-1">Name</label>
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Support FAQ" autoFocus />
          </div>
          <div>
            <label className="text-xs font-medium text-muted-foreground block mb-1">Description (optional)</label>
            <Textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={2} placeholder="What's in here?" />
          </div>
          <p className="text-[11px] text-muted-foreground">
            Documents are embedded with the app's <strong>Azure OpenAI (embeddings)</strong> integration
            (App Settings › Integrations), or the platform default when one is set. Configure it before adding documents.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setShowCreate(false)}>Cancel</Button>
            <Button onClick={() => createMutation.mutate()} isLoading={createMutation.isPending} disabled={!name.trim()}>Create</Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
