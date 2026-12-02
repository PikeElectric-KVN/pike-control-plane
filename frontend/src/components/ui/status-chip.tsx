import { cn } from '@/utils/cn'
import { chipStyle, useIsDarkMode } from '@/utils/statusColor'

/** Same pill geometry as `Badge`, but colored from data (a lookup option's
 *  configured color, or a hash of the value) instead of a design token. */
const CHIP_BASE =
  'inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium transition-colors max-w-full truncate'

export function StatusChip({
  value,
  label,
  color,
  className,
  title,
}: {
  /** The stored value — used for the hash fallback when `color` is unset. */
  value: string
  /** What the user sees. Defaults to `value`. */
  label?: string
  /** "#RRGGBB" from the lookup option, if one is configured. */
  color?: string | null
  className?: string
  title?: string
}) {
  const isDark = useIsDarkMode()
  const text = label ?? value
  return (
    <span
      className={cn(CHIP_BASE, className)}
      style={chipStyle(value, color, isDark)}
      title={title ?? text}
    >
      {text}
    </span>
  )
}

/** A small leading dot for option rows in pickers, where a full chip would
 *  fight with the row's own hover/selected states. */
export function ColorDot({ color, className }: { color?: string | null; className?: string }) {
  if (!color) return null
  // Full-strength, unlike the chip: a 10px dot needs the saturation to read.
  return (
    <span
      className={cn('h-2.5 w-2.5 shrink-0 rounded-full ring-1 ring-inset ring-foreground/10', className)}
      style={{ backgroundColor: color }}
    />
  )
}
