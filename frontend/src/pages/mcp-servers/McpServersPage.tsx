import { useState } from 'react'
import { useParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Plug, Plus, Trash2, AlertCircle, Pencil } from 'lucide-react'
import { mcpServersApi } from '@/api/mcpServers'
import { workflowSecretsApi } from '@/api/workflowSecrets'
import type { McpServer } from '@/types/mcpServer'
import { Button } from '@/components/ui/button'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { Modal } from '@/components/ui/modal'
import { useAppPermissions } from '@/hooks/useAppPermissions'

export function McpServersPage() {
  const { appId } = useParams<{ orgId: string; appId: string }>()
  const { can } = useAppPermissions(appId)
  const qc = useQueryClient()
  const [showModal, setShowModal] = useState(false)
  const [editing, setEditing] = useState<McpServer | null>(null)
  const [form, setForm] = useState({ name: '', url: '', description: '', secret_name: '', allowed_tools: '' })
  const [err, setErr] = useState<string | null>(null)

  const blankForm = { name: '', url: '', description: '', secret_name: '', allowed_tools: '' }
  const openCreate = () => { setEditing(null); setForm(blankForm); setErr(null); setShowModal(true) }
  const openEdit = (s: McpServer) => {
    setEditing(s)
    setForm({
      name: s.name, url: s.url, description: s.description ?? '',
      secret_name: s.secret_name ?? '', allowed_tools: (s.allowed_tools ?? []).join(', '),
    })
    setErr(null)
    setShowModal(true)
  }

  const { data: servers = [], isLoading } = useQuery({
    queryKey: ['mcp-servers', appId],
    queryFn: () => mcpServersApi.list(appId!),
    enabled: !!appId,
  })
  const { data: secrets = [] } = useQuery({
    queryKey: ['workflow-secrets', appId],
    queryFn: () => workflowSecretsApi.list(appId!),
    enabled: !!appId && showModal,
  })

  const saveMutation = useMutation({
    mutationFn: () => {
      const payload = {
        name: form.name.trim(),
        url: form.url.trim(),
        description: form.description.trim() || null,
        secret_name: form.secret_name || null,
        allowed_tools: form.allowed_tools.trim()
          ? form.allowed_tools.split(',').map((s) => s.trim()).filter(Boolean)
          : null,
      }
      return editing
        ? mcpServersApi.update(appId!, editing.id, payload)
        : mcpServersApi.create(appId!, payload)
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['mcp-servers', appId] })
      setShowModal(false); setErr(null); setEditing(null); setForm(blankForm)
    },
    onError: (e: { message?: string }) => setErr(e?.message ?? 'Failed to save MCP server.'),
  })
  const deleteMutation = useMutation({
    mutationFn: (id: string) => mcpServersApi.remove(appId!, id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['mcp-servers', appId] }),
  })

  const canCreate = can('tool', 'create')
  const canEdit = can('tool', 'edit')
  const canDelete = can('tool', 'delete')

  return (
    <div className="space-y-4">
      <PageHeader
        title="MCP Servers"
        description="Remote Model Context Protocol servers. Claude connects to them server-side; attach a server to an agent to give it those tools."
        actions={canCreate ? <Button onClick={openCreate}><Plus className="h-4 w-4 mr-1.5" />Add MCP server</Button> : null}
      />

      {isLoading ? (
        <p className="text-sm text-muted-foreground px-1">Loading…</p>
      ) : servers.length === 0 ? (
        <EmptyState icon={Plug} title="No MCP servers yet" description="Add a remote MCP server (URL), optionally with an auth secret, then attach it to an agent." />
      ) : (
        <div className="rounded-lg border border-border bg-surface divide-y divide-border">
          {servers.map((s: McpServer) => (
            <div key={s.id} className="flex items-center gap-3 px-3 py-2.5">
              <Plug className="h-4 w-4 text-primary shrink-0" />
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium text-foreground truncate">{s.name}</p>
                <p className="text-[11px] text-muted-foreground font-mono truncate">{s.url}</p>
                <p className="text-[11px] text-muted-foreground/70">
                  {s.secret_name ? `auth: secret “${s.secret_name}”` : 'no auth'}
                  {s.allowed_tools?.length ? ` · tools: ${s.allowed_tools.join(', ')}` : ' · all tools'}
                </p>
              </div>
              {canEdit && (
                <button
                  onClick={() => openEdit(s)}
                  className="p-1 rounded text-muted-foreground/50 hover:text-primary hover:bg-primary/10 transition-colors"
                  title="Edit"
                >
                  <Pencil className="h-3.5 w-3.5" />
                </button>
              )}
              {canDelete && (
                <button
                  onClick={() => { if (confirm(`Delete MCP server "${s.name}"?`)) deleteMutation.mutate(s.id) }}
                  className="p-1 rounded text-muted-foreground/50 hover:text-destructive hover:bg-destructive/10 transition-colors"
                  title="Delete"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          ))}
        </div>
      )}

      <Modal open={showModal} onClose={() => { setShowModal(false); setErr(null); setEditing(null) }} title={editing ? 'Edit MCP server' : 'Add MCP server'} size="md">
        <div className="space-y-3">
          <div>
            <label className="text-xs font-medium text-muted-foreground block mb-1">Name</label>
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="github (letters, digits, _ or -)" autoFocus />
          </div>
          <div>
            <label className="text-xs font-medium text-muted-foreground block mb-1">Server URL</label>
            <Input value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} placeholder="https://mcp.example.com/sse" />
          </div>
          <div>
            <label className="text-xs font-medium text-muted-foreground block mb-1">Auth secret (optional)</label>
            <select
              value={form.secret_name}
              onChange={(e) => setForm({ ...form, secret_name: e.target.value })}
              className="w-full h-9 text-sm bg-background border border-border rounded-md px-2 text-foreground"
            >
              <option value="">— none (public server) —</option>
              {secrets.map((sec) => <option key={sec.id} value={sec.name}>{sec.name}</option>)}
            </select>
            <p className="text-[10px] text-muted-foreground mt-0.5">Bearer token is read from this app Secret at run time (never stored here). Create secrets under Workflows → Secrets.</p>
          </div>
          <div>
            <label className="text-xs font-medium text-muted-foreground block mb-1">Allowed tools (optional, comma-separated)</label>
            <Input value={form.allowed_tools} onChange={(e) => setForm({ ...form, allowed_tools: e.target.value })} placeholder="leave blank for all tools" />
          </div>
          <div>
            <label className="text-xs font-medium text-muted-foreground block mb-1">Description (optional)</label>
            <Textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} rows={2} />
          </div>
          {err && <p className="text-xs text-destructive flex items-center gap-1"><AlertCircle className="h-3 w-3" />{err}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => { setShowModal(false); setErr(null); setEditing(null) }}>Cancel</Button>
            <Button onClick={() => saveMutation.mutate()} isLoading={saveMutation.isPending} disabled={!form.name.trim() || !form.url.trim()}>{editing ? 'Save' : 'Add'}</Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
