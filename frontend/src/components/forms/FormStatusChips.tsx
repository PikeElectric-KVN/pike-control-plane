/** The two status readouts that sit next to a form's submit button. Split out
 *  of `formLayout.ts` so that module stays free of components — a file that
 *  mixes the two breaks Fast Refresh.
 */
import { AlertCircle } from 'lucide-react'
import { cn } from '@/utils/cn'

// ── Sticky-bar status ────────────────────────────────────────────────────────

/** "2 fields need attention", next to the submit button. The failure banner
 *  lives at the bottom of a long scrolling form, which is off-screen at the
 *  moment the user clicks Submit; this is where they're already looking. */
export function ErrorSummaryChip({ count, onJump }: { count: number; onJump: () => void }) {
  if (count === 0) return null
  return (
    <button
      type="button"
      onClick={onJump}
      title="Go to the first field that needs attention"
      className="flex items-center gap-1.5 rounded-md border border-destructive/40 bg-destructive/10 px-2 py-1 text-xs font-medium text-destructive hover:bg-destructive/20 transition-colors"
    >
      <AlertCircle className="h-3.5 w-3.5 shrink-0" />
      {count} field{count === 1 ? '' : 's'} need{count === 1 ? 's' : ''} attention
    </button>
  )
}

/** "3 of 8 required" — purely derived from the values already in state, so the
 *  user knows how much is left before they click Submit and find out. */
export function RequiredCounter({ filled, total }: { filled: number; total: number }) {
  if (total === 0) return null
  return (
    <span
      className={cn('text-xs tabular-nums whitespace-nowrap', filled >= total ? 'text-success' : 'text-muted-foreground')}
      title="Required fields filled in on this form"
    >
      {filled} of {total} required
    </span>
  )
}
