import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { Plus, Trash2, User as UserIcon, X } from 'lucide-react'
import { useState } from 'react'
import { membersApi } from '@/api/members'
import { rolesApi } from '@/api/roles'
import { orgsApi } from '@/api/orgs'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/modal'
import { Select } from '@/components/ui/select'
import { Badge } from '@/components/ui/badge'
import { PageHeader } from '@/components/ui/page-header'
import { Input } from '@/components/ui/input'

export function MembersPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const qc = useQueryClient()
  const [showAdd, setShowAdd] = useState(false)
  const [selectedRoleId, setSelectedRoleId] = useState('')
  const [portalOnly, setPortalOnly] = useState(false)
  const [searchQ, setSearchQ] = useState('')
  const [addError, setAddError] = useState<string | null>(null)

  const { data: members = [] } = useQuery({
    queryKey: ['members', orgId, appId],
    queryFn: () => membersApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 0,
  })

  const { data: roles = [] } = useQuery({
    queryKey: ['roles', orgId, appId],
    queryFn: () => rolesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: myMembership } = useQuery({
    queryKey: ['my-membership', appId],
    queryFn: () => membersApi.myMembership(appId!),
    enabled: !!appId,
    staleTime: 0,
  })

  const isAdmin = myMembership?.role_name === 'Admin'

  // Search org members as the user types (accessible to any org member)
  const appMemberUserIds = new Set(members.map((m) => m.user_id))
  const { data: searchResults = [], isFetching: searching } = useQuery({
    queryKey: ['org-member-search', orgId, searchQ],
    queryFn: () => orgsApi.searchMembers(orgId!, searchQ),
    enabled: !!orgId && searchQ.length >= 1,
    staleTime: 10_000,
  })
  const availableMembers = searchResults.filter((m) => !appMemberUserIds.has(m.id))

  const [selectedOrgMember, setSelectedOrgMember] = useState<{ id: string; email: string; full_name: string } | null>(null)

  const addMutation = useMutation({
    mutationFn: () =>
      membersApi.addMember(orgId!, appId!, {
        user_id: selectedOrgMember!.id,
        role_id: selectedRoleId,
        portal_only: portalOnly,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['members', orgId, appId] })
      setShowAdd(false)
      setSelectedOrgMember(null)
      setSelectedRoleId('')
      setPortalOnly(false)
      setSearchQ('')
      setAddError(null)
    },
    onError: (err: Error) => setAddError(err.message ?? 'Failed to add member'),
  })

  const updateRoleMutation = useMutation({
    mutationFn: ({ userId, data }: { userId: string; data: { role_id?: string; portal_only?: boolean } }) =>
      membersApi.update(orgId!, appId!, userId, data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['members', orgId, appId] }),
  })

  const removeMutation = useMutation({
    mutationFn: (userId: string) => membersApi.remove(orgId!, appId!, userId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['members', orgId, appId] }),
  })

  const roleOptions = roles.map((r) => ({ value: r.id, label: r.name }))

  function handleClose() {
    setShowAdd(false)
    setSelectedOrgMember(null)
    setSelectedRoleId('')
    setPortalOnly(false)
    setSearchQ('')
    setAddError(null)
  }

  return (
    <div>
      <PageHeader
        title="Members"
        description="Manage who has access to this app"
        actions={
          isAdmin && (
            <Button size="sm" onClick={() => setShowAdd(true)}>
              <Plus className="h-4 w-4" />
              Add Member
            </Button>
          )
        }
      />

      <div className="rounded-lg border border-border divide-y divide-border bg-card">
        {members.map((m) => (
          <div key={m.id} className="flex items-center justify-between px-4 py-3">
            <div>
              <p className="text-sm font-medium text-foreground">{m.user_full_name || m.user_email}</p>
              <p className="text-xs text-muted-foreground">{m.user_email}</p>
            </div>
            <div className="flex items-center gap-2">
              {isAdmin ? (
                <>
                  {m.is_org_admin ? (
                    <Badge
                      variant="outline"
                      title="Org admins always have full builder access — portal-only does not apply."
                    >
                      Org admin
                    </Badge>
                  ) : (
                    <label
                      className="flex items-center gap-1.5 text-xs text-muted-foreground cursor-pointer select-none"
                      title="Portal only: this member can use the published app per their role, but cannot reach the builder."
                    >
                      <input
                        type="checkbox"
                        checked={m.portal_only}
                        onChange={(e) =>
                          updateRoleMutation.mutate({ userId: m.user_id, data: { portal_only: e.target.checked } })
                        }
                        disabled={updateRoleMutation.isPending}
                        className="h-3.5 w-3.5 rounded accent-primary"
                      />
                      Portal only
                    </label>
                  )}
                  <Select
                    value={m.role_id}
                    onValueChange={(roleId) => updateRoleMutation.mutate({ userId: m.user_id, data: { role_id: roleId } })}
                    options={roleOptions}
                    placeholder="Role"
                    className="w-36 text-sm"
                  />
                  <Button variant="ghost" size="icon-sm" onClick={() => removeMutation.mutate(m.user_id)}>
                    <Trash2 className="h-3.5 w-3.5 text-destructive" />
                  </Button>
                </>
              ) : (
                <>
                  {m.portal_only && !m.is_org_admin && <Badge variant="outline">Portal only</Badge>}
                  <Badge variant="outline">{m.role_name}</Badge>
                </>
              )}
            </div>
          </div>
        ))}
        {members.length === 0 && (
          <p className="text-sm text-muted-foreground text-center py-8">No members yet</p>
        )}
      </div>

      <Modal open={showAdd} onClose={handleClose} title="Add Member" size="sm">
        <div className="space-y-4">
          <p className="text-xs text-muted-foreground">
            Select an org member to add to this app. To invite someone new, use{' '}
            <span className="font-medium text-foreground">Org Settings → Invite by Email</span>.
          </p>

          {/* User picker */}
          {selectedOrgMember ? (
            <div className="flex items-center gap-2 rounded-md border border-primary/40 bg-primary/5 px-3 py-2">
              <UserIcon className="h-3.5 w-3.5 text-primary shrink-0" />
              <span className="text-sm text-foreground flex-1">
                {selectedOrgMember.full_name}{' '}
                <span className="text-muted-foreground">({selectedOrgMember.email})</span>
              </span>
              <button onClick={() => { setSelectedOrgMember(null); setSearchQ('') }}>
                <X className="h-3.5 w-3.5 text-muted-foreground hover:text-foreground" />
              </button>
            </div>
          ) : (
            <div className="relative">
              <Input
                placeholder="Search org members…"
                value={searchQ}
                onChange={(e) => setSearchQ(e.target.value)}
              />
              {searchQ.length >= 1 && (
                <div className="absolute z-10 mt-1 w-full rounded-md border border-border bg-popover shadow-md max-h-48 overflow-y-auto">
                  {searching && (
                    <p className="px-3 py-2 text-xs text-muted-foreground">Searching…</p>
                  )}
                  {!searching && availableMembers.length === 0 && (
                    <p className="px-3 py-2 text-xs text-muted-foreground">No org members found</p>
                  )}
                  {availableMembers.map((u) => (
                    <button
                      key={u.id}
                      onClick={() => { setSelectedOrgMember(u); setSearchQ('') }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-sm text-left hover:bg-secondary transition-colors"
                    >
                      <UserIcon className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                      <span className="font-medium text-foreground">{u.full_name}</span>
                      <span className="text-muted-foreground text-xs">{u.email}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          <Select
            label="Role"
            value={selectedRoleId}
            onValueChange={setSelectedRoleId}
            options={roleOptions}
            placeholder="Select a role…"
          />

          <label className="flex items-start gap-2 text-sm text-foreground cursor-pointer select-none">
            <input
              type="checkbox"
              checked={portalOnly}
              onChange={(e) => setPortalOnly(e.target.checked)}
              className="mt-0.5 h-4 w-4 rounded accent-primary"
            />
            <span>
              Portal only
              <span className="block text-xs text-muted-foreground">
                Can use the published app per their role, but cannot reach the builder.
              </span>
            </span>
          </label>

          {addError && <p className="text-xs text-destructive">{addError}</p>}

          <div className="flex justify-end gap-2 pt-1">
            <Button variant="outline" onClick={handleClose}>Cancel</Button>
            <Button
              onClick={() => addMutation.mutate()}
              disabled={!selectedOrgMember || !selectedRoleId}
              isLoading={addMutation.isPending}
            >
              Add to App
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
