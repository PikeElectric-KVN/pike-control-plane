import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Lock, Plus, RotateCcw, Trash2 } from 'lucide-react'
import { useState } from 'react'

import { workflowSecretsApi, type WorkflowSecret } from '@/api/workflowSecrets'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'

interface SecretsCardProps {
  appId: string
}

export function SecretsCard({ appId }: SecretsCardProps) {
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [value, setValue] = useState('')
  const [createError, setCreateError] = useState<string | null>(null)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editValue, setEditValue] = useState('')

  const { data: secrets = [], isLoading } = useQuery({
    queryKey: ['workflow-secrets', appId],
    queryFn: () => workflowSecretsApi.list(appId),
    enabled: !!appId,
  })

  const createMutation = useMutation({
    mutationFn: () =>
      workflowSecretsApi.create(appId, {
        name: name.trim(),
        description: description.trim() || undefined,
        value,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['workflow-secrets', appId] })
      setName('')
      setDescription('')
      setValue('')
      setShowCreate(false)
      setCreateError(null)
    },
    onError: (e: unknown) => {
      const err = e as { response?: { data?: { detail?: string } } }
      setCreateError(err?.response?.data?.detail ?? 'Failed to create secret')
    },
  })

  const updateMutation = useMutation({
    mutationFn: ({ id, value }: { id: string; value: string }) =>
      workflowSecretsApi.update(appId, id, { value }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['workflow-secrets', appId] })
      setEditingId(null)
      setEditValue('')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => workflowSecretsApi.delete(appId, id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['workflow-secrets', appId] }),
  })

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0">
        <CardTitle className="text-sm flex items-center gap-2">
          <Lock className="h-4 w-4 text-muted-foreground" />
          Secrets
        </CardTitle>
        <Button
          size="sm"
          variant="outline"
          onClick={() => setShowCreate((v) => !v)}
          className="h-7 text-xs"
        >
          <Plus className="h-3.5 w-3.5 mr-1" />
          Add secret
        </Button>
      </CardHeader>
      <CardContent>
        <p className="text-xs text-muted-foreground mb-4">
          Encrypted credentials available to user-defined tools (via
          {' '}<code className="text-[11px]">secrets.get("NAME")</code>) and to workflows
          (via <code className="text-[11px]">{'{{secret:NAME}}'}</code>). Values are
          encrypted at rest and never returned after creation.
        </p>

        {showCreate && (
          <div className="mb-4 p-3 rounded-md border border-border bg-surface/50 space-y-2">
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="h-8 text-xs"
              placeholder="Secret name (e.g. QB_USER_TOKEN)"
            />
            <Input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              className="h-8 text-xs"
              placeholder="Description (optional)"
            />
            <Input
              value={value}
              onChange={(e) => setValue(e.target.value)}
              className="h-8 text-xs"
              type="password"
              placeholder="Secret value"
            />
            {createError && <p className="text-[11px] text-destructive">{createError}</p>}
            <div className="flex gap-2 justify-end">
              <Button
                size="sm"
                variant="outline"
                className="h-7 text-xs"
                onClick={() => {
                  setShowCreate(false)
                  setCreateError(null)
                  setName('')
                  setDescription('')
                  setValue('')
                }}
              >
                Cancel
              </Button>
              <Button
                size="sm"
                className="h-7 text-xs"
                onClick={() => createMutation.mutate()}
                disabled={!name.trim() || !value || createMutation.isPending}
              >
                {createMutation.isPending ? 'Saving…' : 'Save secret'}
              </Button>
            </div>
          </div>
        )}

        {isLoading ? (
          <p className="text-xs text-muted-foreground italic">Loading…</p>
        ) : secrets.length === 0 ? (
          <p className="text-xs text-muted-foreground italic">
            No secrets yet. Add one with the button above.
          </p>
        ) : (
          <div className="space-y-1.5">
            {secrets.map((s: WorkflowSecret) => (
              <div
                key={s.id}
                className="flex items-start justify-between gap-2 p-2.5 rounded-md border border-border bg-surface/30"
              >
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-foreground truncate">{s.name}</p>
                  {s.description && (
                    <p className="text-xs text-muted-foreground truncate">{s.description}</p>
                  )}
                  <p className="text-[11px] text-muted-foreground font-mono mt-1">
                    secrets.get(&quot;{s.name}&quot;)
                  </p>
                  {editingId === s.id && (
                    <div className="mt-2 flex gap-1.5">
                      <Input
                        value={editValue}
                        onChange={(e) => setEditValue(e.target.value)}
                        className="h-7 text-xs flex-1"
                        type="password"
                        placeholder="New value"
                      />
                      <Button
                        size="sm"
                        className="h-7 text-xs"
                        onClick={() => updateMutation.mutate({ id: s.id, value: editValue })}
                        disabled={!editValue || updateMutation.isPending}
                      >
                        {updateMutation.isPending ? 'Saving…' : 'Save'}
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-xs"
                        onClick={() => {
                          setEditingId(null)
                          setEditValue('')
                        }}
                      >
                        Cancel
                      </Button>
                    </div>
                  )}
                </div>
                <div className="flex items-center gap-0.5 shrink-0">
                  <button
                    onClick={() => {
                      setEditingId(editingId === s.id ? null : s.id)
                      setEditValue('')
                    }}
                    className="p-1.5 rounded text-muted-foreground hover:text-foreground hover:bg-white/5 transition-colors"
                    title="Rotate value"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                  </button>
                  <button
                    onClick={() => {
                      if (confirm(`Delete secret "${s.name}"? Tools or workflows referencing it will start failing.`)) {
                        deleteMutation.mutate(s.id)
                      }
                    }}
                    className="p-1.5 rounded text-muted-foreground hover:text-destructive hover:bg-destructive/10 transition-colors"
                    title="Delete secret"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  )
}
