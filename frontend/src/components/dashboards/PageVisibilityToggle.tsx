import { Eye, EyeOff } from 'lucide-react'
import { Button } from '@/components/ui/button'

/**
 * "Show this page in navigation" switch for the page builders.
 *
 * Presentational only — the owning builder persists the flag, because each one
 * writes `layout` differently (the standard builder holds tabs in local state
 * and must not clobber them, the custom builder never writes layout at all).
 */
export function PageVisibilityToggle({ hidden, onChange, disabled }: {
  hidden: boolean
  onChange: (hidden: boolean) => void
  disabled?: boolean
}) {
  return (
    <Button
      variant="outline"
      size="sm"
      disabled={disabled}
      onClick={() => onChange(!hidden)}
      title={hidden
        ? 'Hidden from the app’s page list — reachable only by link (drill-down, record pages). Click to show it.'
        : 'Listed in the app’s page list. Click to hide it.'}
      className={hidden ? 'text-muted-foreground' : undefined}
    >
      {hidden ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
      {hidden ? 'Hidden' : 'In nav'}
    </Button>
  )
}
