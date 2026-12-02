/**
 * The breadcrumb row. The trail it draws is built in `useNavTrail.ts` — see
 * that file for what a crumb is and how the trail follows the history stack.
 */

import { Fragment } from 'react'
import { ChevronRight } from 'lucide-react'
import { cn } from '@/utils/cn'
import type { Crumb } from '@/components/layout/useNavTrail'

/**
 * Renders a trail. Nothing at all for fewer than two crumbs: a breadcrumb
 * showing only where you already are is a strip of dead chrome.
 */
export function NavTrail({ crumbs, onNavigate, className }: {
  crumbs: Crumb[]
  onNavigate: (crumb: Crumb) => void
  className?: string
}) {
  if (crumbs.length < 2) return null
  return (
    <nav
      aria-label="Breadcrumb"
      className={cn(
        'flex items-center gap-0.5 min-w-0 text-xs',
        'overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden',
        className,
      )}
    >
      {crumbs.map((crumb, i) => {
        const isCurrent = i === crumbs.length - 1
        return (
          <Fragment key={`${crumb.path}-${i}`}>
            {i > 0 && <ChevronRight className="h-3 w-3 shrink-0 text-muted-foreground/50" />}
            {isCurrent ? (
              <span
                aria-current="page"
                title={crumb.label}
                className="truncate max-w-[220px] px-1 py-0.5 font-medium text-foreground"
              >
                {crumb.label}
              </span>
            ) : (
              <button
                type="button"
                onClick={() => onNavigate(crumb)}
                title={`Back to ${crumb.label}`}
                className={cn(
                  'truncate max-w-[160px] shrink-0 rounded px-1 py-0.5 transition-colors',
                  'text-muted-foreground hover:text-foreground hover:bg-secondary',
                  'focus:outline-none focus:ring-2 focus:ring-ring',
                )}
              >
                {crumb.label}
              </button>
            )}
          </Fragment>
        )
      })}
    </nav>
  )
}
