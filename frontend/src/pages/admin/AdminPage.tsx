import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useForm } from 'react-hook-form'
import { useState } from 'react'
import { Trash2, AlertTriangle, Building2, Users, ShieldCheck, X, UserPlus, Settings } from 'lucide-react'
import { usersApi, type AdminUser, type SuperAdminEntry, type UserSearchResult } from '@/api/users'
import { orgsApi } from '@/api/orgs'
import { useAuthStore } from '@/store/authStore'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Modal } from '@/components/ui/modal'
import { PageHeader } from '@/components/ui/page-header'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { InfrastructurePanel } from './InfrastructurePanel'
import { PromotionsPanel } from './PromotionsPanel'

type CreateOrgForm = { name: string; slug: string }

export function AdminPage() {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { user: currentUser } = useAuthStore()
  // Deep-linkable (`?tab=promotions` — the Topbar's promotions badge links there).
  const [searchParams, setSearchParams] = useSearchParams()
  const tab = searchParams.get('tab') || 'access'
  const [deleteTarget, setDeleteTarget] = useState<AdminUser | null>(null)
  const [deleteOrgTarget, setDeleteOrgTarget] = useState<{ id: string; name: string } | null>(null)

  // User list search state
  const [userSearchQ, setUserSearchQ] = useState('')

  // Super admin search state
  const [saSearchQ, setSaSearchQ] = useState('')
  const [saSelected, setSaSelected] = useState<UserSearchResult | null>(null)

  const { data: users = [], isLoading: usersLoading } = useQuery({
    queryKey: ['admin-users'],
    queryFn: () => usersApi.listAll(),
  })

  const filteredUsers = userSearchQ.trim()
    ? users.filter((u: AdminUser) =>
        u.full_name?.toLowerCase().includes(userSearchQ.toLowerCase()) ||
        u.email.toLowerCase().includes(userSearchQ.toLowerCase())
      )
    : users

  const { data: superAdmins = [], isLoading: saLoading } = useQuery({
    queryKey: ['admin-superadmins'],
    queryFn: () => usersApi.listSuperAdmins(),
  })

  const { data: saSearchResults = [], isFetching: saSearching } = useQuery({
    queryKey: ['user-search', saSearchQ],
    queryFn: () => usersApi.search(saSearchQ),
    enabled: saSearchQ.length >= 2 && !saSelected,
    staleTime: 10_000,
  })

  const { register, handleSubmit, reset, setValue, watch } = useForm<CreateOrgForm>()
  const orgName = watch('name')
  const orgSlug = watch('slug')

  const { data: allOrgs = [] } = useQuery({
    queryKey: ['admin-orgs'],
    queryFn: () => orgsApi.list(),
  })

  const createOrgMutation = useMutation({
    mutationFn: (data: CreateOrgForm) => orgsApi.create(data),
    onSuccess: (org) => {
      reset()
      qc.invalidateQueries({ queryKey: ['orgs'] })
      qc.invalidateQueries({ queryKey: ['admin-orgs'] })
      navigate(`/orgs/${org.id}`)
    },
  })

  const deleteOrgMutation = useMutation({
    mutationFn: (orgId: string) => orgsApi.deleteOrg(orgId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['orgs'] })
      qc.invalidateQueries({ queryKey: ['admin-orgs'] })
      setDeleteOrgTarget(null)
    },
  })

  const deleteUserMutation = useMutation({
    mutationFn: (userId: string) => usersApi.deleteUser(userId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['admin-users'] })
      setDeleteTarget(null)
    },
  })

  const addSuperAdminMutation = useMutation({
    mutationFn: (userId: string) => usersApi.addSuperAdmin(userId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['admin-superadmins'] })
      setSaSelected(null)
      setSaSearchQ('')
    },
  })

  const removeSuperAdminMutation = useMutation({
    mutationFn: (userId: string) => usersApi.removeSuperAdmin(userId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['admin-superadmins'] }),
  })

  function handleNameChange(e: React.ChangeEvent<HTMLInputElement>) {
    const name = e.target.value
    setValue('name', name, { shouldDirty: true })
    setValue('slug', name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, ''))
  }

  if (!currentUser?.is_super_admin) {
    navigate('/home', { replace: true })
    return null
  }

  return (
    <div>
      <PageHeader title="Admin" />

      {/* Four cards in one column was already at its limit; the data plane adds
          two more. Tabs keep each pane narrow enough to read at max-w-5xl. */}
      <Tabs value={tab} onValueChange={(v) => setSearchParams({ tab: v }, { replace: true })} className="max-w-5xl">
        <TabsList>
          <TabsTrigger value="access">Access</TabsTrigger>
          <TabsTrigger value="organizations">Organizations</TabsTrigger>
          <TabsTrigger value="infrastructure">Infrastructure</TabsTrigger>
          <TabsTrigger value="promotions">Promotions</TabsTrigger>
        </TabsList>

        <TabsContent value="access" className="space-y-6">

        {/* Super Admins */}
        <Card>
          <CardHeader>
            <CardTitle className="text-sm flex items-center gap-2">
              <ShieldCheck className="h-4 w-4" />
              Super Admins
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            {/* Add super admin */}
            <div className="rounded-md border border-border p-3 space-y-3">
              <p className="text-xs font-semibold text-muted-foreground uppercase tracking-wide">Add Super Admin</p>
              <div className="relative">
                {saSelected ? (
                  <div className="flex items-center gap-2 rounded-md border border-primary/40 bg-primary/5 px-3 py-2">
                    <span className="text-sm text-foreground flex-1">
                      {saSelected.full_name}{' '}
                      <span className="text-muted-foreground">({saSelected.email})</span>
                    </span>
                    <button onClick={() => { setSaSelected(null); setSaSearchQ('') }}>
                      <X className="h-3.5 w-3.5 text-muted-foreground hover:text-foreground" />
                    </button>
                  </div>
                ) : (
                  <>
                    <Input
                      placeholder="Search by name or email…"
                      value={saSearchQ}
                      onChange={(e) => setSaSearchQ(e.target.value)}
                    />
                    {saSearchQ.length >= 2 && (
                      <div className="absolute z-10 mt-1 w-full rounded-md border border-border bg-popover shadow-md">
                        {saSearching && <p className="px-3 py-2 text-xs text-muted-foreground">Searching…</p>}
                        {!saSearching && saSearchResults.length === 0 && (
                          <p className="px-3 py-2 text-xs text-muted-foreground">No users found</p>
                        )}
                        {saSearchResults.map((u) => (
                          <button
                            key={u.id}
                            onClick={() => { setSaSelected(u); setSaSearchQ('') }}
                            className="w-full flex items-center gap-2 px-3 py-2 text-sm text-left hover:bg-secondary transition-colors"
                          >
                            <span className="font-medium text-foreground">{u.full_name}</span>
                            <span className="text-muted-foreground">{u.email}</span>
                          </button>
                        ))}
                      </div>
                    )}
                  </>
                )}
              </div>
              <Button
                size="sm"
                onClick={() => saSelected && addSuperAdminMutation.mutate(saSelected.id)}
                disabled={!saSelected}
                isLoading={addSuperAdminMutation.isPending}
              >
                <UserPlus className="h-3.5 w-3.5" />
                Add
              </Button>
            </div>

            {/* Super admin list */}
            {saLoading ? (
              <p className="text-xs text-muted-foreground py-2">Loading…</p>
            ) : (
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border bg-muted/40">
                    <th className="text-left px-4 py-2.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">User</th>
                    <th className="w-10" />
                  </tr>
                </thead>
                <tbody>
                  {superAdmins.map((sa: SuperAdminEntry) => {
                    const isSelf = sa.id === currentUser?.id
                    return (
                      <tr key={sa.id} className="border-b border-border last:border-0">
                        <td className="px-4 py-3">
                          <div className="flex items-center gap-2">
                            <div>
                              <p className="font-medium text-foreground">{sa.full_name}</p>
                              <p className="text-xs text-muted-foreground">{sa.email}</p>
                            </div>
                            {sa.from_env && (
                              <span className="text-[10px] bg-muted/60 text-muted-foreground rounded px-1.5 py-0.5">
                                env
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-2 py-3">
                          {!isSelf && !sa.from_env && (
                            <button
                              onClick={() => removeSuperAdminMutation.mutate(sa.id)}
                              disabled={removeSuperAdminMutation.isPending}
                              className="p-1 rounded text-muted-foreground hover:text-destructive hover:bg-destructive/10 transition-colors disabled:opacity-50"
                              title="Remove super admin"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            )}
          </CardContent>
        </Card>

        {/* Users */}
        <Card>
          <CardHeader>
            <CardTitle className="text-sm flex items-center gap-2">
              <Users className="h-4 w-4" />
              Users
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="mb-3">
              <Input
                placeholder="Search by name or email…"
                value={userSearchQ}
                onChange={(e) => setUserSearchQ(e.target.value)}
              />
            </div>
            {usersLoading ? (
              <p className="text-xs text-muted-foreground py-2">Loading…</p>
            ) : (
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border bg-muted/40">
                    <th className="text-left px-4 py-2.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">User</th>
                    <th className="text-left px-4 py-2.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Joined</th>
                    <th className="w-10" />
                  </tr>
                </thead>
                <tbody>
                  {filteredUsers.length === 0 ? (
                    <tr>
                      <td colSpan={3} className="px-4 py-3 text-xs text-muted-foreground">No users found</td>
                    </tr>
                  ) : filteredUsers.map((u: AdminUser) => {
                    const isSelf = u.id === currentUser?.id
                    return (
                      <tr key={u.id} className="border-b border-border last:border-0">
                        <td className="px-4 py-3">
                          <p className="font-medium text-foreground">{u.full_name}</p>
                          <p className="text-xs text-muted-foreground">{u.email}</p>
                        </td>
                        <td className="px-4 py-3 text-xs text-muted-foreground">
                          {new Date(u.created_at).toLocaleDateString()}
                        </td>
                        <td className="px-2 py-3">
                          {!isSelf && (
                            <button
                              onClick={() => setDeleteTarget(u)}
                              className="p-1 rounded text-muted-foreground hover:text-destructive hover:bg-destructive/10 transition-colors"
                              title="Delete user"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            )}
          </CardContent>
        </Card>

        </TabsContent>

        <TabsContent value="organizations" className="space-y-6">

        {/* Create Organization */}
        <Card>
          <CardHeader>
            <CardTitle className="text-sm flex items-center gap-2">
              <Building2 className="h-4 w-4" />
              Create Organization
            </CardTitle>
          </CardHeader>
          <CardContent>
            <form
              onSubmit={handleSubmit((d) => createOrgMutation.mutate(d))}
              className="space-y-4"
            >
              <Input
                label="Name"
                placeholder="Acme Corp"
                {...register('name', { required: true })}
                onChange={handleNameChange}
              />
              <Input
                label="Slug"
                placeholder="acme-corp"
                {...register('slug', { required: true })}
              />
              <Button
                type="submit"
                size="sm"
                isLoading={createOrgMutation.isPending}
                disabled={!orgName?.trim() || !orgSlug?.trim()}
              >
                Create Organization
              </Button>
            </form>
          </CardContent>
        </Card>

        {/* Organizations */}
        <Card>
          <CardHeader>
            <CardTitle className="text-sm flex items-center gap-2">
              <Building2 className="h-4 w-4" />
              Organizations
            </CardTitle>
          </CardHeader>
          <CardContent>
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border bg-muted/40">
                  <th className="text-left px-4 py-2.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Name</th>
                  <th className="text-left px-4 py-2.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Slug</th>
                  <th className="text-left px-4 py-2.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Shard</th>
                  <th className="text-left px-4 py-2.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Data plane</th>
                  <th className="w-20" />
                </tr>
              </thead>
              <tbody>
                {allOrgs.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="px-4 py-3 text-xs text-muted-foreground">No organizations</td>
                  </tr>
                ) : allOrgs.map((org) => (
                  <tr key={org.id} className="border-b border-border last:border-0">
                    <td className="px-4 py-3">
                      <button
                        onClick={() => navigate(`/orgs/${org.id}`)}
                        className="font-medium text-foreground hover:text-primary transition-colors text-left"
                      >
                        {org.name}
                      </button>
                    </td>
                    <td className="px-4 py-3 text-xs text-muted-foreground">{org.slug}</td>
                    {/* Null shard_id is shown as "—", not as the default shard it
                        resolves to. They route identically and mean different
                        things to whoever is deciding what still needs moving. */}
                    <td className="px-4 py-3 text-xs font-mono text-muted-foreground">
                      {org.shard_id ?? '—'}
                    </td>
                    <td className="px-4 py-3">
                      {org.data_plane_status === 'moving' ? (
                        <Badge
                          variant="warning"
                          title="Quiesced by scripts/move_org.py. Every record request for this org returns 503 with a Retry-After until the move finishes."
                        >
                          moving
                        </Badge>
                      ) : (
                        <Badge variant="secondary">active</Badge>
                      )}
                    </td>
                    <td className="px-2 py-3 flex items-center gap-1">
                      <button
                        onClick={() => navigate(`/orgs/${org.id}/settings`)}
                        className="p-1 rounded text-muted-foreground hover:text-primary hover:bg-primary/10 transition-colors"
                        title="Org settings & members"
                      >
                        <Settings className="h-3.5 w-3.5" />
                      </button>
                      <button
                        onClick={() => setDeleteOrgTarget({ id: org.id, name: org.name })}
                        className="p-1 rounded text-muted-foreground hover:text-destructive hover:bg-destructive/10 transition-colors"
                        title="Delete org"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>

        </TabsContent>

        <TabsContent value="infrastructure">
          <InfrastructurePanel />
        </TabsContent>

        <TabsContent value="promotions">
          <PromotionsPanel />
        </TabsContent>

      </Tabs>

      {/* Delete user confirmation */}
      <Modal
        open={!!deleteTarget}
        onClose={() => setDeleteTarget(null)}
        title="Delete User"
        size="sm"
      >
        <div className="space-y-4">
          <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
            <AlertTriangle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
            <p className="text-sm text-destructive">
              This will permanently delete <strong>{deleteTarget?.full_name}</strong> ({deleteTarget?.email}) and remove them from all organizations. This <strong>cannot be undone</strong>.
            </p>
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setDeleteTarget(null)}>Cancel</Button>
            <Button
              variant="destructive"
              onClick={() => deleteTarget && deleteUserMutation.mutate(deleteTarget.id)}
              isLoading={deleteUserMutation.isPending}
            >
              Delete User
            </Button>
          </div>
        </div>
      </Modal>

      {/* Delete org confirmation */}
      <Modal
        open={!!deleteOrgTarget}
        onClose={() => setDeleteOrgTarget(null)}
        title="Delete Organization"
        size="sm"
      >
        <div className="space-y-4">
          <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
            <AlertTriangle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
            <p className="text-sm text-destructive">
              This will permanently delete <strong>{deleteOrgTarget?.name}</strong> and all its apps, tables, and members. This <strong>cannot be undone</strong>.
            </p>
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setDeleteOrgTarget(null)}>Cancel</Button>
            <Button
              variant="destructive"
              onClick={() => deleteOrgTarget && deleteOrgMutation.mutate(deleteOrgTarget.id)}
              isLoading={deleteOrgMutation.isPending}
            >
              Delete Organization
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
