/** "Shared from Corporate · read-only · synced 2m ago" — on a copy of another
 *  org's shared table, wherever the table is shown. */
import { Share2 } from 'lucide-react'
import type { ReplicaInfo } from '@/types/table'
import { cn } from '@/utils/cn'
import { syncedAgo } from '@/utils/syncedAgo'

export function ReplicaBadge({ replica, compact, className }: { replica: ReplicaInfo | null | undefined; compact?: boolean; className?: string }) {
  if (!replica) return null
  const ended = replica.status !== 'active'
  const tone = ended ? 'bg-muted text-muted-foreground' : replica.last_error ? 'bg-warning/20 text-warning' : 'bg-info/20 text-info'
  const from = replica.provider_org_name ?? 'another organization'
  const detail = ended
    ? 'share ended'
    : replica.last_error ? 'sync failing' : syncedAgo(replica.last_synced_at)
  return (
    <span
      className={cn('inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium', tone, className)}
      title={`Read-only copy of '${replica.share_name}' shared by ${from}. ${ended ? 'The share has ended; its rows were removed.' : 'Kept in sync automatically; change the data in that organization.'}${replica.last_error ? ` Last error: ${replica.last_error}` : ''}`}
    >
      <Share2 className="h-3 w-3" />
      {compact ? 'Shared' : `Shared from ${from}`} · read-only · {detail}
    </span>
  )
}
