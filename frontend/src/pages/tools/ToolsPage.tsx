import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams } from 'react-router-dom'
import { Plus, Wrench, Trash2, Search, ChevronLeft, ChevronRight } from 'lucide-react'
import { useState, useMemo } from 'react'
import { useForm } from 'react-hook-form'
import { toolsApi } from '@/api/tools'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Modal } from '@/components/ui/modal'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import type { Tool } from '@/types/tool'

export function ToolsPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { can } = useAppPermissions(appId)
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [toolToDelete, setToolToDelete] = useState<Tool | null>(null)
  const { register, handleSubmit, reset } = useForm<{ name: string; description: string }>()

  const [query, setQuery] = useState('')
  const [typeFilter, setTypeFilter] = useState<'all' | 'custom' | 'system'>('all')
  const [page, setPage] = useState(1)
  const PAGE_SIZE = 12

  const { data: tools = [] } = useQuery({
    queryKey: ['tools', orgId, appId],
    queryFn: () => toolsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const customCount = useMemo(() => tools.filter((t) => !t.is_system).length, [tools])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return tools.filter((t) => {
      if (typeFilter === 'custom' && t.is_system) return false
      if (typeFilter === 'system' && !t.is_system) return false
      if (!q) return true
      return t.name.toLowerCase().includes(q) || (t.description ?? '').toLowerCase().includes(q)
    })
  }, [tools, query, typeFilter])

  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
  const currentPage = Math.min(page, pageCount)
  const paged = filtered.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE)

  const createMutation = useMutation({
    mutationFn: (data: { name: string; description: string }) =>
      toolsApi.create(orgId!, appId!, { name: data.name, description: data.description }),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['tools', orgId, appId] })
      setShowCreate(false)
      setCreateError(null)
      reset()
      navigate(`/orgs/${orgId}/apps/${appId}/tools/${created.id}`)
    },
    onError: (err: { message?: string }) => {
      setCreateError(err?.message ?? 'Failed to create tool.')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (toolId: string) => toolsApi.delete(orgId!, appId!, toolId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['tools', orgId, appId] })
      setToolToDelete(null)
    },
  })

  return (
    <div>
      <PageHeader
        title="Tools"
        description="Saved Python scripts that agents can call."
        actions={
          <Button size="sm" onClick={() => setShowCreate(true)} disabled={!can('tool', 'create')}>
            <Plus className="h-4 w-4" />
            New Tool
          </Button>
        }
      />

      {tools.length === 0 ? (
        <EmptyState
          icon={Wrench}
          title="No tools yet"
          description="Tools are reusable Python snippets agents can invoke."
          action={{ label: 'Create Tool', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <>
          {/* Search + type filter */}
          <div className="flex items-center gap-3 mb-4 flex-wrap">
            <div className="relative flex-1 min-w-[200px] max-w-sm">
              <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground/60 pointer-events-none" />
              <Input
                value={query}
                onChange={(e) => { setQuery(e.target.value); setPage(1) }}
                placeholder="Search tools by name or description…"
                className="pl-8"
              />
            </div>
            <div className="inline-flex rounded-md border border-border bg-surface p-0.5 text-xs">
              {([
                ['all', `All (${tools.length})`],
                ['custom', `Custom (${customCount})`],
                ['system', `System (${tools.length - customCount})`],
              ] as const).map(([val, label]) => (
                <button
                  key={val}
                  onClick={() => { setTypeFilter(val); setPage(1) }}
                  className={
                    'px-2.5 py-1 rounded transition-colors ' +
                    (typeFilter === val
                      ? 'bg-primary text-primary-foreground font-medium'
                      : 'text-muted-foreground hover:text-foreground')
                  }
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {filtered.length === 0 ? (
            <p className="text-sm text-muted-foreground italic px-1 py-8 text-center">
              {query.trim()
                ? `No ${typeFilter === 'all' ? '' : typeFilter + ' '}tools match “${query}”.`
                : typeFilter === 'custom'
                  ? 'No custom tools in this app yet — click “New Tool” to create one.'
                  : 'No tools to show.'}
            </p>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
              {paged.map((t) => (
                <Card
                  key={t.id}
                  className={
                    (t.is_system
                      // System tools are non-interactive in the list — they're platform metadata.
                      ? 'cursor-default opacity-90'
                      : 'cursor-pointer hover:border-primary/50') +
                    ' transition-colors group/card relative h-44 flex flex-col'
                  }
                  onClick={t.is_system ? undefined : () => navigate(`/orgs/${orgId}/apps/${appId}/tools/${t.id}`)}
                >
                  {/* Delete affordance hidden on system tools — they're platform-managed. */}
                  {!t.is_system && (
                    <div className="absolute top-2 right-2 flex gap-1 opacity-0 group-hover/card:opacity-100 transition-all z-10">
                      <button
                        onClick={(e) => { e.stopPropagation(); setToolToDelete(t) }}
                        className="p-1 rounded text-muted-foreground/30 hover:text-destructive hover:bg-destructive/10 transition-colors"
                        title="Delete tool"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  )}
                  <CardHeader className="shrink-0 pb-2">
                    <CardTitle className="text-sm flex items-center gap-2 pr-6">
                      <span className="truncate">{t.name}</span>
                      {t.is_system && (
                        <span className="text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded bg-accent/15 text-accent font-medium shrink-0">
                          System
                        </span>
                      )}
                    </CardTitle>
                  </CardHeader>
                  {/* Scrollable body so long descriptions don't blow out the fixed card height. */}
                  <CardContent className="flex-1 min-h-0 overflow-y-auto pt-0">
                    {t.description
                      ? <CardDescription>{t.description}</CardDescription>
                      : <p className="text-xs italic text-muted-foreground/40">No description</p>}
                  </CardContent>
                </Card>
              ))}
            </div>
          )}

          {/* Pagination */}
          {filtered.length > PAGE_SIZE && (
            <div className="flex items-center justify-between mt-4 text-xs text-muted-foreground">
              <span>
                Showing {(currentPage - 1) * PAGE_SIZE + 1}–{Math.min(currentPage * PAGE_SIZE, filtered.length)} of {filtered.length}
              </span>
              <div className="flex items-center gap-2">
                <Button variant="outline" size="sm" disabled={currentPage <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>
                  <ChevronLeft className="h-4 w-4" />
                </Button>
                <span>Page {currentPage} of {pageCount}</span>
                <Button variant="outline" size="sm" disabled={currentPage >= pageCount} onClick={() => setPage((p) => Math.min(pageCount, p + 1))}>
                  <ChevronRight className="h-4 w-4" />
                </Button>
              </div>
            </div>
          )}
        </>
      )}

      <Modal open={!!toolToDelete} onClose={() => setToolToDelete(null)} title="Delete Tool" size="sm">
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Are you sure you want to delete <span className="font-semibold text-foreground">{toolToDelete?.name}</span>? This cannot be undone.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setToolToDelete(null)}>Cancel</Button>
            <Button
              variant="destructive"
              isLoading={deleteMutation.isPending}
              onClick={() => toolToDelete && deleteMutation.mutate(toolToDelete.id)}
            >
              Delete
            </Button>
          </div>
        </div>
      </Modal>

      <Modal open={showCreate} onClose={() => { setShowCreate(false); setCreateError(null) }} title="Create Tool" size="sm">
        <form onSubmit={handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <Input label="Tool Name" placeholder="lookup_customer" required {...register('name')} />
          <Textarea label="Description" placeholder="What does this tool do? Agents see this when deciding when to call it." {...register('description')} />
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
