import type { ReactNode } from 'react'
import { cn } from '@/utils/cn'

/**
 * A vertical activity rail: a hairline with a node per event and the event's
 * content to its right. Deliberately dumb — it owns the rail geometry and
 * nothing else, so the record panel's activity feed, the audit log and any
 * future feed can share one look without sharing a data shape.
 *
 *     <Timeline>
 *       <TimelineItem icon={<MessageSquare className="h-3 w-3" />} tone="primary"
 *                     title="Kiran commented" meta="2h ago">
 *         …body…
 *       </TimelineItem>
 *     </Timeline>
 */

export type TimelineTone = 'default' | 'primary' | 'success' | 'destructive'

/** Token pairs only — nothing hardcoded, so the rail survives all 12 themes. */
const TONE: Record<TimelineTone, string> = {
  default: 'bg-muted text-muted-foreground border-border',
  primary: 'bg-primary/10 text-primary border-primary/30',
  success: 'bg-success/10 text-success border-success/30',
  destructive: 'bg-destructive/10 text-destructive border-destructive/30',
}

export function Timeline({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn('relative', className)}>{children}</div>
}

/** A date/section divider that interrupts the rail. */
export function TimelineSeparator({ label }: { label: string }) {
  return (
    <div className="relative flex items-center gap-2 py-2">
      <span className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground bg-card pr-2 z-10">
        {label}
      </span>
      <span className="flex-1 h-px bg-border" />
    </div>
  )
}

export function TimelineItem({
  icon,
  tone = 'default',
  title,
  meta,
  children,
  actions,
  /** The rail is drawn by each item, so the last one stops it rather than
   *  trailing a stub line past the final node. */
  last = false,
  className,
}: {
  icon: ReactNode
  tone?: TimelineTone
  title: ReactNode
  meta?: ReactNode
  children?: ReactNode
  actions?: ReactNode
  last?: boolean
  className?: string
}) {
  return (
    <div className={cn('group relative flex gap-2.5 pb-3', className)}>
      {/* Rail segment, behind the node */}
      {!last && <span className="absolute left-[13px] top-7 bottom-0 w-px bg-border" aria-hidden />}

      <span
        className={cn(
          'relative z-10 h-[26px] w-[26px] shrink-0 rounded-full border flex items-center justify-center',
          TONE[tone],
        )}
      >
        {icon}
      </span>

      <div className="flex-1 min-w-0 pt-0.5">
        <div className="flex items-baseline gap-2">
          <span className="text-xs text-foreground min-w-0 [overflow-wrap:anywhere]">{title}</span>
          {meta && <span className="text-[10px] text-muted-foreground shrink-0">{meta}</span>}
          {actions && <span className="ml-auto shrink-0">{actions}</span>}
        </div>
        {children && <div className="mt-1">{children}</div>}
      </div>
    </div>
  )
}
