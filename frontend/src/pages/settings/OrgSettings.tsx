import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { useForm } from 'react-hook-form'
import { useEffect, useState } from 'react'
import { Shield, User as UserIcon, UserPlus, X, AlertTriangle, Trash2, Mail, Check, Link2 } from 'lucide-react'
import { orgsApi, type OrgMember, type OrgInvite } from '@/api/orgs'
import { usersApi, type UserSearchResult } from '@/api/users'
import { formatRelative } from '@/utils/formatters'
import { useAuthStore } from '@/store/authStore'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Modal } from '@/components/ui/modal'
import { PageHeader } from '@/components/ui/page-header'
import { IntegrationsCard } from '@/components/integrations/IntegrationsCard'
import { cn } from '@/utils/cn'

const ROLE_OPTIONS: { value: OrgMember['role']; label: string }[] = [
  { value: 'member', label: 'Member' },
  { value: 'admin', label: 'Admin' },
  { value: 'owner', label: 'Owner' },
]

const ROLE_STYLE: Record<OrgMember['role'], string> = {
  member: 'bg-muted/50 text-muted-foreground',
  admin: 'bg-yellow-500/15 text-yellow-400',
  owner: 'bg-primary/15 text-primary',
}

export function OrgSettings() {
  const { orgId } = useParams<{ orgId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { user: currentUser } = useAuthStore()

  const [searchQ, setSearchQ] = useState('')
  const [selectedUser, setSelectedUser] = useState<UserSearchResult | null>(null)
  const [addRole, setAddRole] = useState<OrgMember['role']>('member')
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false)
  const [showInviteModal, setShowInviteModal] = useState(false)
  const [inviteEmail, setInviteEmail] = useState('')
  const [inviteRole, setInviteRole] = useState<'member' | 'admin'>('member')
  const [inviteError, setInviteError] = useState<string | null>(null)
  const [copiedToken, setCopiedToken] = useState<string | null>(null)

  const { data: org } = useQuery({
    queryKey: ['org', orgId],
    queryFn: () => orgsApi.get(orgId!),
    enabled: !!orgId,
  })

  const { data: myRole } = useQuery({
    queryKey: ['my-org-role', orgId],
    queryFn: () => orgsApi.myRole(orgId!),
    enabled: !!orgId,
  })

  const isAdmin = myRole?.is_admin ?? false
  const isOwner = myRole?.role === 'owner'

  const { data: members = [] } = useQuery({
    queryKey: ['org-members', orgId],
    queryFn: () => orgsApi.listMembers(orgId!),
    enabled: !!orgId && isAdmin,
  })

  const { data: searchResults = [], isFetching: searching } = useQuery({
    queryKey: ['user-search', searchQ],
    queryFn: () => usersApi.search(searchQ),
    enabled: searchQ.length >= 2 && !selectedUser,
    staleTime: 10_000,
  })

  const { register, handleSubmit, reset, formState: { isDirty } } = useForm<{ name: string }>()

  useEffect(() => {
    if (org) reset({ name: org.name })
  }, [org, reset])

  const updateMutation = useMutation({
    mutationFn: (data: { name: string }) => orgsApi.update(orgId!, data),
    onSuccess: (_, variables) => {
      reset(variables)
      qc.invalidateQueries({ queryKey: ['org', orgId] })
      qc.invalidateQueries({ queryKey: ['orgs'] })
    },
  })

  const appCreationRoleMutation = useMutation({
    mutationFn: (role: string) => orgsApi.update(orgId!, { app_creation_role: role }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['org', orgId] }),
  })

  const roleMutation = useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: string }) =>
      orgsApi.updateMemberRole(orgId!, userId, role),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['org-members', orgId] })
      qc.invalidateQueries({ queryKey: ['my-org-role', orgId] })
    },
  })

  const deleteOrgMutation = useMutation({
    mutationFn: () => orgsApi.deleteOrg(orgId!),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['orgs'] })
      navigate('/')
    },
  })

  const [addMemberError, setAddMemberError] = useState<string | null>(null)

  const addMemberMutation = useMutation({
    mutationFn: () => orgsApi.addMember(orgId!, selectedUser!.id, addRole),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['org-members', orgId] })
      setSelectedUser(null)
      setSearchQ('')
      setAddRole('member')
      setAddMemberError(null)
    },
    onError: (err: Error) => setAddMemberError(err.message ?? 'Failed to add member'),
  })

  const removeMemberMutation = useMutation({
    mutationFn: (userId: string) => orgsApi.removeMember(orgId!, userId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['org-members', orgId] }),
  })

  const { data: orgInvites = [] } = useQuery<OrgInvite[]>({
    queryKey: ['org-invites', orgId],
    queryFn: () => orgsApi.listOrgInvites(orgId!),
    enabled: !!orgId && isAdmin,
    staleTime: 0,
  })

  const inviteMutation = useMutation({
    mutationFn: () => orgsApi.inviteByEmail(orgId!, { invitee_email: inviteEmail, role: inviteRole }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['org-invites', orgId] })
      setShowInviteModal(false)
      setInviteEmail('')
      setInviteRole('member')
      setInviteError(null)
    },
    onError: (err: Error) => setInviteError(err.message ?? 'Failed to send invite'),
  })

  const cancelInviteMutation = useMutation({
    mutationFn: (inviteId: string) => orgsApi.cancelOrgInvite(orgId!, inviteId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['org-invites', orgId] }),
  })

  function copyInviteLink(token: string) {
    const url = `${window.location.origin}/accept-org-invite/${token}`
    navigator.clipboard.writeText(url)
    setCopiedToken(token)
    setTimeout(() => setCopiedToken(null), 2000)
  }

  return (
    <div>
      <PageHeader title="Organization Settings" />

      <div className="max-w-2xl space-y-6">
        {/* General */}
        <Card>
          <CardHeader>
            <CardTitle className="text-sm">General</CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleSubmit((d) => updateMutation.mutate(d))} className="space-y-4">
              <Input label="Organization Name" disabled={!isAdmin} {...register('name')} />
              {isAdmin && (
                <Button type="submit" size="sm" isLoading={updateMutation.isPending} disabled={!isDirty}>
                  Save Changes
                </Button>
              )}
            </form>
          </CardContent>
        </Card>

        {/* App creation permission — admins only */}
        {isAdmin && (
          <Card>
            <CardHeader>
              <CardTitle className="text-sm">Permissions</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="flex items-center justify-between gap-4">
                <div>
                  <p className="text-sm font-medium text-foreground">Minimum role to create apps</p>
                  <p className="text-xs text-muted-foreground mt-0.5">
                    Only members with this role or higher can create new apps.
                  </p>
                </div>
                <select
                  value={org?.app_creation_role ?? 'admin'}
                  disabled={appCreationRoleMutation.isPending}
                  onChange={(e) => appCreationRoleMutation.mutate(e.target.value)}
                  className="rounded-md border border-border bg-background px-2 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
                >
                  <option value="member">Member</option>
                  <option value="admin">Admin</option>
                  <option value="owner">Owner</option>
                </select>
              </div>
            </CardContent>
          </Card>
        )}

        {/* Members — admins only */}
        {isAdmin && (
          <Card>
            <CardHeader>
              <CardTitle className="text-sm flex items-center justify-between">
                <span className="flex items-center gap-2">
                  <Shield className="h-4 w-4" />
                  Members
                </span>
                <button
                  onClick={() => setShowInviteModal(true)}
                  className="flex items-center gap-1.5 text-xs font-medium text-primary hover:text-primary/80 transition-colors"
                >
                  <Mail className="h-3.5 w-3.5" />
                  Invite by Email
                </button>
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              {/* Add member */}
              <div className="rounded-md border border-border p-3 space-y-3">
                <p className="text-xs font-semibold text-muted-foreground uppercase tracking-wide">Add Member</p>
                <div className="relative">
                  {selectedUser ? (
                    <div className="flex items-center gap-2 rounded-md border border-primary/40 bg-primary/5 px-3 py-2">
                      <UserIcon className="h-3.5 w-3.5 text-primary" />
                      <span className="text-sm text-foreground flex-1">{selectedUser.full_name} <span className="text-muted-foreground">({selectedUser.email})</span></span>
                      <button onClick={() => { setSelectedUser(null); setSearchQ('') }}>
                        <X className="h-3.5 w-3.5 text-muted-foreground hover:text-foreground" />
                      </button>
                    </div>
                  ) : (
                    <>
                      <Input
                        placeholder="Search by name or email…"
                        value={searchQ}
                        onChange={(e) => setSearchQ(e.target.value)}
                      />
                      {searchQ.length >= 2 && (
                        <div className="absolute z-10 mt-1 w-full rounded-md border border-border bg-popover shadow-md">
                          {searching && (
                            <p className="px-3 py-2 text-xs text-muted-foreground">Searching…</p>
                          )}
                          {!searching && searchResults.length === 0 && (
                            <p className="px-3 py-2 text-xs text-muted-foreground">No users found</p>
                          )}
                          {searchResults.map((u) => (
                            <button
                              key={u.id}
                              onClick={() => { setSelectedUser(u); setSearchQ('') }}
                              className="w-full flex items-center gap-2 px-3 py-2 text-sm text-left hover:bg-secondary transition-colors"
                            >
                              <UserIcon className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                              <span className="font-medium text-foreground">{u.full_name}</span>
                              <span className="text-muted-foreground">{u.email}</span>
                            </button>
                          ))}
                        </div>
                      )}
                    </>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <select
                    value={addRole}
                    onChange={(e) => setAddRole(e.target.value as OrgMember['role'])}
                    disabled={!selectedUser}
                    className="rounded-md border border-border bg-background px-2 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
                  >
                    {ROLE_OPTIONS.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                  <Button
                    size="sm"
                    onClick={() => addMemberMutation.mutate()}
                    disabled={!selectedUser}
                    isLoading={addMemberMutation.isPending}
                  >
                    <UserPlus className="h-3.5 w-3.5" />
                    Add
                  </Button>
                </div>
                {!selectedUser && (
                  <p className="text-xs text-muted-foreground">
                    Search for a user above and click their name to select them, then click Add.
                  </p>
                )}
                {addMemberError && (
                  <p className="text-xs text-destructive mt-1">{addMemberError}</p>
                )}
              </div>

              {/* Member list */}
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border bg-muted/40">
                    <th className="text-left px-4 py-2.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Member</th>
                    <th className="text-left px-4 py-2.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground w-40">Role</th>
                    <th className="w-10" />
                  </tr>
                </thead>
                <tbody>
                  {members.length === 0 && (
                    <tr>
                      <td colSpan={3} className="px-4 py-6 text-center text-xs text-muted-foreground">
                        No organization members yet
                      </td>
                    </tr>
                  )}
                  {members.map((m) => {
                    const isSelf = m.user_id === currentUser?.id
                    const canEdit = (isOwner || isAdmin) && !isSelf
                    const canRemove = !isSelf && (isOwner || isAdmin)
                    return (
                      <tr key={m.id} className="border-b border-border last:border-0">
                        <td className="px-4 py-3">
                          <div className="flex items-center gap-2">
                            <div className="h-7 w-7 rounded-full bg-primary/10 flex items-center justify-center shrink-0">
                              <UserIcon className="h-3.5 w-3.5 text-primary" />
                            </div>
                            <div>
                              <p className="font-medium text-foreground">{m.full_name}</p>
                              <p className="text-xs text-muted-foreground">{m.email}</p>
                            </div>
                            {isSelf && <span className="text-[10px] text-muted-foreground">(you)</span>}
                          </div>
                        </td>
                        <td className="px-4 py-3">
                          {canEdit ? (
                            <select
                              value={m.role}
                              onChange={(e) => roleMutation.mutate({ userId: m.user_id, role: e.target.value })}
                              disabled={roleMutation.isPending}
                              className="rounded-md border border-border bg-background px-2 py-1 text-xs focus:outline-none focus:ring-2 focus:ring-ring disabled:opacity-50 cursor-pointer"
                            >
                              {ROLE_OPTIONS.map((o) => (
                                <option key={o.value} value={o.value}>
                                  {o.label}
                                </option>
                              ))}
                            </select>
                          ) : (
                            <span className={cn('inline-flex items-center rounded px-2 py-0.5 text-xs font-medium', ROLE_STYLE[m.role])}>
                              {ROLE_OPTIONS.find((o) => o.value === m.role)?.label ?? m.role}
                            </span>
                          )}
                        </td>
                        <td className="px-2 py-3">
                          {canRemove && (
                            <button
                              onClick={() => removeMemberMutation.mutate(m.user_id)}
                              disabled={removeMemberMutation.isPending}
                              className="p-1 rounded text-muted-foreground hover:text-destructive hover:bg-destructive/10 transition-colors disabled:opacity-50"
                              title="Remove member"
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

              {/* Pending invitations */}
              {orgInvites.length > 0 && (
                <div className="pt-2">
                  <p className="text-xs font-semibold text-muted-foreground uppercase tracking-wide mb-2">
                    Pending Invitations ({orgInvites.length})
                  </p>
                  <div className="rounded-md border border-border divide-y divide-border">
                    {orgInvites.map((inv) => (
                      <div key={inv.id} className="flex items-center justify-between px-3 py-2">
                        <div className="flex items-center gap-2">
                          <Mail className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                          <div>
                            <p className="text-sm text-foreground">{inv.invitee_email}</p>
                            <p className="text-xs text-muted-foreground capitalize">
                              {inv.role} · expires {formatRelative(inv.expires_at)}
                            </p>
                          </div>
                        </div>
                        <div className="flex items-center gap-1">
                          <button
                            onClick={() => copyInviteLink(inv.token)}
                            title="Copy invite link"
                            className="p-1 rounded text-muted-foreground hover:text-foreground transition-colors"
                          >
                            {copiedToken === inv.token
                              ? <Check className="h-3.5 w-3.5 text-success" />
                              : <Link2 className="h-3.5 w-3.5" />}
                          </button>
                          <button
                            onClick={() => cancelInviteMutation.mutate(inv.id)}
                            title="Cancel invite"
                            className="p-1 rounded text-muted-foreground hover:text-destructive hover:bg-destructive/10 transition-colors"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        )}
        {/* Integrations (org-level SendGrid for org-invite emails) — admins only */}
        {isAdmin && orgId && <IntegrationsCard scope="org" scopeId={orgId} />}

        {/* Danger zone — admins only */}
        {isAdmin && (
          <Card className="border-destructive/40">
            <CardHeader>
              <CardTitle className="text-sm text-destructive flex items-center gap-2">
                <AlertTriangle className="h-4 w-4" />
                Danger Zone
              </CardTitle>
            </CardHeader>
            <CardContent className="flex items-center justify-between gap-4">
              <div>
                <p className="text-sm font-medium text-foreground">Delete this organization</p>
                <p className="text-xs text-muted-foreground mt-0.5">
                  Permanently deletes the org and all its apps, data, and members. This cannot be undone.
                </p>
              </div>
              <Button variant="destructive" size="sm" onClick={() => setShowDeleteConfirm(true)}>
                Delete Org
              </Button>
            </CardContent>
          </Card>
        )}
      </div>

      {/* Invite by email modal */}
      <Modal
        open={showInviteModal}
        onClose={() => { setShowInviteModal(false); setInviteEmail(''); setInviteError(null) }}
        title="Invite to Organization"
        size="sm"
      >
        <div className="space-y-4">
          <p className="text-xs text-muted-foreground">
            Send an email invitation. The recipient will join the org when they accept the link.
          </p>
          <div>
            <label className="text-xs font-medium text-foreground block mb-1">Email address</label>
            <input
              type="email"
              value={inviteEmail}
              onChange={(e) => setInviteEmail(e.target.value)}
              placeholder="colleague@example.com"
              className="w-full rounded-md border border-border bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
            />
          </div>
          <div>
            <label className="text-xs font-medium text-foreground block mb-1">Role</label>
            <select
              value={inviteRole}
              onChange={(e) => setInviteRole(e.target.value as 'member' | 'admin')}
              className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
            >
              <option value="member">Member</option>
              <option value="admin">Admin</option>
            </select>
          </div>
          {inviteError && <p className="text-xs text-destructive">{inviteError}</p>}
          <div className="flex justify-end gap-2 pt-1">
            <Button variant="outline" onClick={() => { setShowInviteModal(false); setInviteEmail(''); setInviteError(null) }}>
              Cancel
            </Button>
            <Button
              onClick={() => inviteMutation.mutate()}
              disabled={!inviteEmail.trim()}
              isLoading={inviteMutation.isPending}
            >
              Send Invite
            </Button>
          </div>
        </div>
      </Modal>

      <Modal
        open={showDeleteConfirm}
        onClose={() => setShowDeleteConfirm(false)}
        title="Delete Organization"
        size="sm"
      >
        <div className="space-y-4">
          <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
            <AlertTriangle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
            <p className="text-sm text-destructive">
              This will permanently delete <strong>{org?.name}</strong> and everything inside it —
              all apps, tables, data, workflows, and members. This <strong>cannot be undone</strong>.
            </p>
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setShowDeleteConfirm(false)}>Cancel</Button>
            <Button
              variant="destructive"
              onClick={() => deleteOrgMutation.mutate()}
              isLoading={deleteOrgMutation.isPending}
            >
              Yes, delete everything
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
