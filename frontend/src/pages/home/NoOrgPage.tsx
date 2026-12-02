import { useState } from 'react'
import { Building2, Plus, LockKeyhole, ChevronDown } from 'lucide-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { useForm } from 'react-hook-form'
import { useAuthStore } from '@/store/authStore'
import { orgsApi } from '@/api/orgs'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'

function slugify(name: string) {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')
}

export function NoOrgPage() {
  const { user } = useAuthStore()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const { register, handleSubmit, reset, setValue } = useForm<{ name: string; slug: string }>()

  const { data: orgs, isLoading } = useQuery({
    queryKey: ['orgs'],
    queryFn: () => orgsApi.list(),
  })

  const createMutation = useMutation({
    mutationFn: (data: { name: string; slug: string }) => orgsApi.create(data),
    onSuccess: (org) => {
      qc.invalidateQueries({ queryKey: ['orgs'] })
      setShowCreate(false)
      reset()
      navigate(`/orgs/${org.id}`)
    },
  })

  if (isLoading) return null

  const hasOrgs = orgs && orgs.length > 0

  return (
    <div className="flex flex-col items-center justify-center h-full text-center py-24">
      {hasOrgs ? (
        <>
          <Building2 className="h-10 w-10 text-muted-foreground/30 mb-4" />
          <p className="text-sm font-medium text-muted-foreground">Select an Organization</p>
          <p className="text-xs text-muted-foreground/60 mt-1 max-w-xs">
            Choose an organization to continue.
          </p>
          <div className="mt-4 relative">
            <select
              defaultValue=""
              onChange={(e) => e.target.value && navigate(`/orgs/${e.target.value}`)}
              className="appearance-none rounded-md border border-border bg-background pl-3 pr-8 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring cursor-pointer min-w-48"
            >
              <option value="" disabled>Select an organization…</option>
              {orgs.map((org) => (
                <option key={org.id} value={org.id}>{org.name}</option>
              ))}
            </select>
            <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
          </div>
        </>
      ) : user?.is_super_admin ? (
        <>
          <Building2 className="h-10 w-10 text-muted-foreground/30 mb-4" />
          <p className="text-sm font-medium text-muted-foreground">No organization selected</p>
          <p className="text-xs text-muted-foreground/60 mt-1 mb-4">
            Create your first organization to get started.
          </p>
          <Button size="sm" onClick={() => setShowCreate(true)}>
            <Plus className="h-3.5 w-3.5" />
            New Organization
          </Button>
        </>
      ) : (
        <>
          <LockKeyhole className="h-10 w-10 text-muted-foreground/30 mb-4" />
          <p className="text-sm font-medium text-muted-foreground">No Organization Access</p>
          <p className="text-xs text-muted-foreground/60 mt-1 max-w-xs">
            Your account hasn't been added to any organization yet. Contact an administrator to get access to an existing organization.
          </p>
        </>
      )}

      <Modal open={showCreate} onClose={() => { setShowCreate(false); reset() }} title="New Organization" size="sm">
        <form
          onSubmit={handleSubmit((d) => createMutation.mutate(d))}
          className="space-y-4"
        >
          <Input
            label="Organization Name"
            placeholder="Acme Corp"
            required
            {...register('name', {
              onChange: (e) => setValue('slug', slugify(e.target.value)),
            })}
          />
          <Input
            label="Slug"
            placeholder="acme-corp"
            required
            {...register('slug')}
          />
          <p className="text-xs text-muted-foreground -mt-2">
            Used in URLs — lowercase letters, numbers, and hyphens only.
          </p>
          {createMutation.isError && (
            <p className="text-xs text-destructive">
              {(createMutation.error as Error)?.message ?? 'Failed to create organization'}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setShowCreate(false); reset() }}>
              Cancel
            </Button>
            <Button type="submit" isLoading={createMutation.isPending}>
              Create
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
