import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { useState } from 'react'
import { Bell, Check, CheckCheck, Trash2, ThumbsUp, ThumbsDown } from 'lucide-react'
import { notificationsApi, approvalsApi, extractApprovalId, cleanMessage, type Notification } from '@/api/notifications'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { PageHeader } from '@/components/ui/page-header'
import { formatDateTime } from '@/utils/formatters'

export function NotificationsPage() {
  const { orgId } = useParams<{ orgId: string }>()
  const qc = useQueryClient()
  const [filter, setFilter] = useState<'all' | 'unread'>('all')

  const { data: notifications = [], isError } = useQuery({
    queryKey: ['notifications', orgId],
    queryFn: () => notificationsApi.list(100),
    enabled: !!orgId,
  })

  const markReadMutation = useMutation({
    mutationFn: (id: string) => notificationsApi.markRead(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications', orgId] }),
  })

  const markAllReadMutation = useMutation({
    mutationFn: () => notificationsApi.markAllRead(),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications', orgId] }),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => notificationsApi.delete(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications', orgId] }),
  })

  const displayed = filter === 'unread' ? notifications.filter((n) => !n.is_read) : notifications
  const unreadCount = notifications.filter((n) => !n.is_read).length

  if (isError) {
    return (
      <div className="p-6 text-destructive text-sm">Failed to load notifications.</div>
    )
  }

  return (
    <div>
      <PageHeader
        title="Notifications"
        description="Stay up to date with activity across your workspace."
        actions={
          unreadCount > 0 ? (
            <Button
              variant="outline"
              size="sm"
              onClick={() => markAllReadMutation.mutate()}
              disabled={markAllReadMutation.isPending}
            >
              <CheckCheck className="h-4 w-4 mr-1.5" />
              Mark all read
            </Button>
          ) : undefined
        }
      />

      {/* Filter tabs */}
      <div className="flex gap-1 mb-4 border-b border-border">
        {(['all', 'unread'] as const).map((f) => (
          <button
            key={f}
            onClick={() => setFilter(f)}
            className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors ${
              filter === f
                ? 'border-primary text-primary'
                : 'border-transparent text-muted-foreground hover:text-foreground'
            }`}
          >
            {f === 'all' ? 'All' : 'Unread'}
            {f === 'unread' && unreadCount > 0 && (
              <span className="ml-1.5 inline-flex items-center justify-center rounded-full bg-primary/15 text-primary text-[10px] font-semibold px-1.5 py-0.5 min-w-[18px]">
                {unreadCount}
              </span>
            )}
          </button>
        ))}
      </div>

      {displayed.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-20 text-center">
          <Bell className="h-10 w-10 text-muted-foreground/30 mb-3" />
          <p className="text-sm font-medium text-muted-foreground">
            {filter === 'unread' ? 'No unread notifications' : 'No notifications yet'}
          </p>
        </div>
      ) : (
        <div className="divide-y divide-border border border-border rounded-lg overflow-hidden bg-card">
          {displayed.map((n) => (
            <NotificationRow
              key={n.id}
              notification={n}
              onMarkRead={() => markReadMutation.mutate(n.id)}
              onDelete={() => deleteMutation.mutate(n.id)}
              onApprovalDecision={() => {
                markReadMutation.mutate(n.id)
                qc.invalidateQueries({ queryKey: ['notifications', orgId] })
              }}
            />
          ))}
        </div>
      )}
    </div>
  )
}

function NotificationRow({
  notification: n,
  onMarkRead,
  onDelete,
  onApprovalDecision,
}: {
  notification: Notification
  onMarkRead: () => void
  onDelete: () => void
  onApprovalDecision: () => void
}) {
  const approvalId = extractApprovalId(n.message)
  const displayMessage = cleanMessage(n.message)
  const [decided, setDecided] = useState<'approved' | 'rejected' | null>(null)

  const approveMutation = useMutation({
    mutationFn: () => approvalsApi.approve(approvalId!),
    onSuccess: () => { setDecided('approved'); onApprovalDecision() },
  })
  const rejectMutation = useMutation({
    mutationFn: () => approvalsApi.reject(approvalId!),
    onSuccess: () => { setDecided('rejected'); onApprovalDecision() },
  })

  return (
    <div
      className={`flex items-start gap-3 px-4 py-3 transition-colors ${
        n.is_read ? 'bg-background' : 'bg-primary/5'
      }`}
    >
      {/* Unread dot */}
      <div className="mt-1.5 shrink-0">
        {!n.is_read ? (
          <span className="block h-2 w-2 rounded-full bg-primary" />
        ) : (
          <span className="block h-2 w-2" />
        )}
      </div>

      {/* Content */}
      <div className="flex-1 min-w-0">
        <p className={`text-sm ${n.is_read ? 'text-foreground' : 'font-medium text-foreground'}`}>
          {n.title}
        </p>
        <p className="text-xs text-muted-foreground mt-0.5 leading-relaxed">{displayMessage}</p>

        {/* Approval actions */}
        {approvalId && !decided && (
          <div className="flex items-center gap-2 mt-2">
            <Button
              size="sm"
              variant="outline"
              className="h-7 text-xs gap-1.5 text-success border-success/40 hover:bg-success/10"
              onClick={() => approveMutation.mutate()}
              isLoading={approveMutation.isPending}
              disabled={rejectMutation.isPending}
            >
              <ThumbsUp className="h-3 w-3" />
              Approve
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="h-7 text-xs gap-1.5 text-destructive border-destructive/40 hover:bg-destructive/10"
              onClick={() => rejectMutation.mutate()}
              isLoading={rejectMutation.isPending}
              disabled={approveMutation.isPending}
            >
              <ThumbsDown className="h-3 w-3" />
              Reject
            </Button>
          </div>
        )}
        {approvalId && decided && (
          <p className={`text-xs mt-2 font-medium ${decided === 'approved' ? 'text-success' : 'text-destructive'}`}>
            {decided === 'approved' ? '✓ Approved' : '✗ Rejected'}
          </p>
        )}

        <p className="text-[11px] text-muted-foreground/60 mt-1">{formatDateTime(n.created_at)}</p>
      </div>

      {/* Actions */}
      <div className="flex items-center gap-1 shrink-0">
        {!n.is_read && (
          <Button variant="ghost" size="icon" className="h-7 w-7" title="Mark as read" onClick={onMarkRead}>
            <Check className="h-3.5 w-3.5" />
          </Button>
        )}
        <Button
          variant="ghost"
          size="icon"
          className="h-7 w-7 text-muted-foreground hover:text-destructive"
          title="Delete"
          onClick={onDelete}
        >
          <Trash2 className="h-3.5 w-3.5" />
        </Button>
      </div>
    </div>
  )
}
