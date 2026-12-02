import { AlertTriangle, Inbox, type LucideIcon } from 'lucide-react'
import { cn } from '@/utils/cn'

/**
 * The "nothing to show" block every data widget renders instead of leaving its
 * box blank.
 *
 * A widget whose source resolves to zero rows used to render as a tall empty
 * rectangle — the reader cannot tell an empty table from a broken widget from a
 * page still loading. One shared block, sized to its content, means an empty
 * widget still looks finished and the card around it can shrink to fit.
 *
 * Deliberately quiet: this sits inside a page of real content, so it is a line
 * of muted text with a faint icon, not an illustration.
 */
export function WidgetEmpty({
  icon: Icon = Inbox,
  message,
  hint,
  action,
  className,
}: {
  icon?: LucideIcon
  /** One line: what is missing ("No deals yet"). */
  message: string
  /** Optional second line: what to do about it. */
  hint?: string
  action?: React.ReactNode
  className?: string
}) {
  return (
    <div className={cn('flex flex-col items-center justify-center gap-1.5 px-4 py-8 text-center', className)}>
      <Icon className="h-6 w-6 text-muted-foreground/30" />
      <p className="text-xs font-medium text-muted-foreground">{message}</p>
      {hint && <p className="max-w-[46ch] text-[11px] text-muted-foreground/70">{hint}</p>}
      {action}
    </div>
  )
}

/** The same block for a widget that failed rather than one that is empty —
 *  a rejected query, a source that no longer exists. Red enough to notice,
 *  quiet enough not to shout on a page full of working widgets. */
export function WidgetError({ message, hint, className }: { message: string; hint?: string; className?: string }) {
  return (
    <div className={cn('flex flex-col items-center justify-center gap-1.5 px-4 py-8 text-center', className)}>
      <AlertTriangle className="h-6 w-6 text-destructive/50" />
      <p className="text-xs font-medium text-destructive">{message}</p>
      {hint && <p className="max-w-[46ch] text-[11px] text-muted-foreground">{hint}</p>}
    </div>
  )
}
