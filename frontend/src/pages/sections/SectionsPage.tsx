import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { Plus, Layers, Settings2, Trash2, Sparkles } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { sectionsApi } from '@/api/sections'
import { orgsApi } from '@/api/orgs'
import { Button } from '@/components/ui/button'
import { Card, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Modal } from '@/components/ui/modal'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import type { Section } from '@/types/report'

export function SectionsPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { can } = useAppPermissions(appId)
  const navigate = useNavigate()
  const qc = useQueryClient()

  const { data: orgRole } = useQuery({
    queryKey: ['my-org-role', orgId],
    queryFn: () => orgsApi.myRole(orgId!),
    enabled: !!orgId,
    staleTime: 30_000,
  })
  const isOrgViewer = orgRole?.role === 'viewer'
  const [showCreate, setShowCreate] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<Section | null>(null)
  const { register, handleSubmit, reset } = useForm<{ name: string; description: string }>()

  const { data: sections = [] } = useQuery({
    queryKey: ['sections', orgId, appId],
    queryFn: () => sectionsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => sectionsApi.delete(orgId!, appId!, id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['sections', orgId, appId] })
      setDeleteTarget(null)
    },
  })

  const createMutation = useMutation({
    mutationFn: (data: { name: string; description: string }) =>
      sectionsApi.create(orgId!, appId!, data),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['sections', orgId, appId] })
      setShowCreate(false)
      setCreateError(null)
      reset()
      // Sections always open straight into the AI/code builder.
      navigate(`/orgs/${orgId}/apps/${appId}/sections/${created.id}`)
    },
    onError: (err: any) => {
      setCreateError(err?.response?.data?.detail ?? 'Failed to create. You may not have permission.')
    },
  })

  return (
    <div>
      <PageHeader
        title="Sections"
        description="Reusable AI-built UI blocks you can drop into any page"
        actions={
          !isOrgViewer && (
            <Button size="sm" onClick={() => setShowCreate(true)} disabled={!can('section', 'create')}>
              <Plus className="h-4 w-4" />
              New Section
            </Button>
          )
        }
      />

      {sections.length === 0 ? (
        <EmptyState
          icon={Layers}
          title="No sections yet"
          description="Create a section to build a custom, reusable block with AI — then embed it on any page."
          action={!isOrgViewer ? { label: 'Create Section', onClick: () => setShowCreate(true) } : undefined}
        />
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {sections.map((s) => (
            <Card key={s.id} className="hover:border-primary/50 transition-colors cursor-pointer"
              onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/sections/${s.id}`)}
            >
              <CardHeader>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <CardTitle className="text-sm">{s.name}</CardTitle>
                    <CardDescription className="min-h-[1.25rem]">{s.description ?? ''}</CardDescription>
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      onClick={(e) => { e.stopPropagation(); navigate(`/orgs/${orgId}/apps/${appId}/sections/${s.id}`) }}
                      className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
                      title="Edit section"
                    >
                      <Settings2 className="h-3.5 w-3.5" />
                    </button>
                    <button
                      onClick={(e) => { e.stopPropagation(); setDeleteTarget(s) }}
                      className="p-1 rounded text-muted-foreground hover:text-destructive hover:bg-destructive/10 transition-colors"
                      title="Delete section"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              </CardHeader>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 pb-3 pt-2 border-t border-border mt-0">
                <span className="flex items-center gap-1 text-xs text-primary">
                  <Sparkles className="h-3 w-3" />
                  {s.content ? 'AI-built block' : 'Empty — generate with AI'}
                </span>
              </div>
            </Card>
          ))}
        </div>
      )}

      <Modal open={!!deleteTarget} onClose={() => setDeleteTarget(null)} title="Delete Section" size="sm">
        <p className="text-sm text-muted-foreground mb-4">
          Are you sure you want to delete <span className="font-medium text-foreground">{deleteTarget?.name}</span>?
          Any page embedding this section will show a "section not found" placeholder. This cannot be undone.
        </p>
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={() => setDeleteTarget(null)}>Cancel</Button>
          <Button
            variant="destructive"
            isLoading={deleteMutation.isPending}
            onClick={() => deleteTarget && deleteMutation.mutate(deleteTarget.id)}
          >
            Delete
          </Button>
        </div>
      </Modal>

      <Modal open={showCreate} onClose={() => { setShowCreate(false); setCreateError(null) }} title="Create Section" size="sm">
        <form onSubmit={handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <Input label="Section Name" placeholder="Order tracker" required {...register('name')} />
          <Textarea label="Description" placeholder="What does this section do?" {...register('description')} />
          {createError && <p className="text-sm text-destructive">{createError}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setShowCreate(false); setCreateError(null) }}>Cancel</Button>
            <Button type="submit" isLoading={createMutation.isPending}>Create</Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
