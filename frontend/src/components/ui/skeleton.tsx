import { cn } from '@/utils/cn'

/**
 * Loading placeholder shaped like the content it stands in for.
 *
 * Prefer this over `Spinner` for content that has a known shape (rows, cards,
 * fields) — a skeleton preserves layout so the page doesn't jump when data
 * lands, and reads as "loading" where a pulsing block reads as "disabled".
 * Reserve `Spinner` for indeterminate in-place actions, e.g. inside a button.
 *
 * The sweep is a child element rather than a CSS `::after`, since Tailwind
 * can't target pseudo-elements without a plugin. `motion-reduce` drops the
 * animation for users who ask for that.
 */
export function Skeleton({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn('relative overflow-hidden rounded-sm bg-muted', className)}
      aria-hidden="true"
      {...props}
    >
      <div className="absolute inset-0 -translate-x-full animate-shimmer bg-gradient-to-r from-transparent via-foreground/10 to-transparent motion-reduce:hidden" />
    </div>
  )
}

/** A block of stacked text lines. Last line is short, like real prose. */
export function SkeletonText({ lines = 3, className }: { lines?: number; className?: string }) {
  return (
    <div className={cn('flex flex-col gap-2', className)}>
      {Array.from({ length: lines }).map((_, i) => (
        <Skeleton key={i} className={cn('h-3', i === lines - 1 && 'w-2/3')} />
      ))}
    </div>
  )
}

/** Placeholder rows for a table body while the first page of data loads. */
export function SkeletonRows({ rows = 5, cols = 4 }: { rows?: number; cols?: number }) {
  return (
    <>
      {Array.from({ length: rows }).map((_, r) => (
        <tr key={r}>
          {Array.from({ length: cols }).map((_, c) => (
            <td key={c} className="px-3 py-2.5">
              <Skeleton className="h-3.5" />
            </td>
          ))}
        </tr>
      ))}
    </>
  )
}
