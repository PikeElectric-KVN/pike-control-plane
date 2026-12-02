import { useParams, useNavigate, Link } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { CheckCircle, XCircle, Loader2, Building2 } from 'lucide-react'
import { orgsApi } from '@/api/orgs'
import { useAuthStore } from '@/store/authStore'
import { Button } from '@/components/ui/button'
import { BrandLogo, useBrandThemeClass } from '@/components/layout/BrandLogo'
import { cn } from '@/utils/cn'

export function AcceptOrgInvitePage() {
  const brandTheme = useBrandThemeClass()
  const { token } = useParams<{ token: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { token: authToken } = useAuthStore()
  const isLoggedIn = !!authToken

  const { data: invite, isLoading, error } = useQuery({
    queryKey: ['org-invite-detail', token],
    queryFn: () => orgsApi.getOrgInviteDetail(token!),
    enabled: !!token,
    retry: false,
  })

  const acceptMutation = useMutation({
    mutationFn: () => orgsApi.acceptOrgInvite(token!),
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ['orgs'] })
      qc.invalidateQueries({ queryKey: ['org-members', data.org_id] })
      navigate(`/orgs/${data.org_id}`, { replace: true })
    },
  })

  return (
    <div className={cn(brandTheme, 'min-h-screen flex items-center justify-center bg-background px-4')}>
      <div className="w-full max-w-md">
        <div className="text-center mb-8">
          <h1 className="mb-3 flex justify-center"><BrandLogo className="h-14" /></h1>
        </div>

        <div className="rounded-lg border border-border bg-card p-8 shadow-sm text-center space-y-5">
          {isLoading && (
            <div className="flex flex-col items-center gap-3 py-4">
              <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
              <p className="text-sm text-muted-foreground">Loading invite…</p>
            </div>
          )}

          {error && (
            <div className="flex flex-col items-center gap-3 py-4">
              <XCircle className="h-10 w-10 text-danger" />
              <p className="text-base font-semibold text-foreground">Invalid invite</p>
              <p className="text-sm text-muted-foreground">
                This invite link is invalid, expired, or has already been used.
              </p>
              <Link to="/login">
                <Button variant="outline" size="sm" className="mt-2">Go to login</Button>
              </Link>
            </div>
          )}

          {invite && invite.status !== 'pending' && (
            <div className="flex flex-col items-center gap-3 py-4">
              <XCircle className="h-10 w-10 text-warning" />
              <p className="text-base font-semibold text-foreground">Invite no longer valid</p>
              <p className="text-sm text-muted-foreground capitalize">
                This invite has been {invite.status}.
              </p>
            </div>
          )}

          {invite && invite.status === 'pending' && (
            <>
              <div className="flex flex-col items-center gap-2">
                <div className="h-14 w-14 rounded-full bg-primary/10 flex items-center justify-center mb-1">
                  <Building2 className="h-7 w-7 text-primary" />
                </div>
                <h2 className="text-lg font-semibold text-foreground">
                  You've been invited to join{' '}
                  <span className="text-primary">{invite.org_name}</span>
                </h2>
                <p className="text-sm text-muted-foreground">
                  Join as <span className="font-medium text-foreground capitalize">{invite.role}</span>
                </p>
              </div>

              {acceptMutation.isSuccess ? (
                <div className="flex flex-col items-center gap-2 py-2">
                  <CheckCircle className="h-8 w-8 text-success" />
                  <p className="text-sm text-success font-medium">Joined successfully! Redirecting…</p>
                </div>
              ) : !isLoggedIn ? (
                <div className="space-y-3 pt-2">
                  <p className="text-sm text-muted-foreground">
                    Sign in to accept this invitation.
                  </p>
                  <Link to="/login" state={{ from: `/accept-org-invite/${token}` }}>
                    <Button className="w-full">Sign in to accept</Button>
                  </Link>
                  <Link to="/register" state={{ from: `/accept-org-invite/${token}` }}>
                    <Button variant="outline" className="w-full">Create account</Button>
                  </Link>
                </div>
              ) : (
                <div className="pt-2">
                  {acceptMutation.error && (
                    <p className="text-sm text-danger mb-3">
                      {(acceptMutation.error as any)?.response?.data?.detail ?? 'Failed to accept invite'}
                    </p>
                  )}
                  <Button
                    className="w-full"
                    onClick={() => acceptMutation.mutate()}
                    isLoading={acceptMutation.isPending}
                  >
                    Accept invitation
                  </Button>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  )
}
